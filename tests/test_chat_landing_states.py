"""The chat landing's state selection — every cell of the matrix, named.

The landing has to resolve three things before it can render anything:

  * WHO is reading (`_chat_landing_role`) — there is no role enum in this
    product, so the three audiences are derived from what a reader can do;
  * WHICH page state this is (`_chat_landing_state`);
  * for the selected agent, WHICH of the several empties it is in
    (`_chat_agent_state`), and whether each authored question may be offered
    at all (`_chat_starter_offerable`, `_chat_agent_reach`).

All three used to be re-derived at every call site — the template branched on
`admin_notice`/`home_no_reach`, the client branched on "is the starter list
empty", and the two disagreed about what an empty list meant. These pin the
single resolution, cell by cell, over fakes rather than through a render: a
state test that needs a seeded instance is a state test nobody extends.

The offer rule these guard is the hard one: **a suggestion may only be shown
if the selected agent can complete it right now.** Four independent ways it
can fail (source gone, grant gone, package empty, capability missing) each get
a test, because each one used to produce a confident, specific, unanswerable
question.
"""

from __future__ import annotations

import json

import pytest

from app.web import router as web_router


# ---------------------------------------------------------------------------
# Who is reading
# ---------------------------------------------------------------------------


class TestTheAudience:
    """Three audiences, each one a permission boundary that exists in code.

    Connecting a source, registering a table and creating a data package (with
    its `example_questions`) are all `require_admin`; creating an AGENT is only
    `require_session_token`. So "can administer agents but not the instance" is
    a real, reachable authority — the brief's business admin — and "owns no
    agents" is a reader for whom every agent-shaped state is unreachable.
    """

    def test_an_instance_admin_is_an_admin_whether_or_not_they_own_agents(self):
        assert web_router._chat_landing_role(is_admin=True, owns_agents=False) == "admin"
        assert web_router._chat_landing_role(is_admin=True, owns_agents=True) == "admin"

    def test_a_non_admin_who_owns_an_agent_is_the_agent_owner(self):
        assert web_router._chat_landing_role(is_admin=False, owns_agents=True) == "agent_owner"

    def test_a_non_admin_who_owns_nothing_is_a_plain_user(self):
        assert web_router._chat_landing_role(is_admin=False, owns_agents=False) == "user"

    def test_an_admin_whose_authority_is_suppressed_reads_as_a_non_admin(self):
        """View-as and paused elevation are not a fourth audience.

        `is_user_admin()` returns EFFECTIVE authority — False for the subject of
        an active view-as and for an admin who paused their own elevation — so
        both resolve to one of the two audiences above and see what they are
        previewing rather than what they could do. Nothing here needs a branch
        for them; this pins that nothing grows one.
        """
        suppressed = web_router._chat_landing_role(is_admin=False, owns_agents=True)
        assert suppressed == "agent_owner"


# ---------------------------------------------------------------------------
# Which page state
# ---------------------------------------------------------------------------


class TestThePageState:
    def test_an_admin_on_an_instance_with_nothing_registered_gets_the_setup_state(self):
        assert (
            web_router._chat_landing_state(role="admin", nothing_registered=True, reachable_tables=0, returning=True)
            == "setup"
        )

    @pytest.mark.parametrize("role", ["user", "agent_owner"])
    def test_a_reader_who_can_reach_nothing_is_told_so_without_a_call_to_action(self, role):
        """The setup state is admin-only by construction, because the action in
        it is. Everyone else gets the FACT — which is the thing the ordinary
        landing withheld from them — and no button, because connecting a source
        is `require_admin` and a button that 403s is worse than the sentence.
        """
        assert (
            web_router._chat_landing_state(role=role, nothing_registered=True, reachable_tables=0, returning=True)
            == "no_reach"
        )

    def test_an_admin_never_gets_the_no_reach_state(self):
        """ "Ask your admin for access" is the one sentence that cannot be true
        for the admin. An admin with zero reach is in the setup state or in the
        ordinary one, never in this."""
        assert (
            web_router._chat_landing_state(role="admin", nothing_registered=False, reachable_tables=0, returning=True)
            != "no_reach"
        )

    def test_a_first_time_reader_with_data_in_reach_gets_the_introduction(self):
        assert (
            web_router._chat_landing_state(role="user", nothing_registered=False, reachable_tables=12, returning=False)
            == "first"
        )

    def test_a_returning_reader_does_not(self):
        assert (
            web_router._chat_landing_state(role="user", nothing_registered=False, reachable_tables=12, returning=True)
            == "returning"
        )

    def test_a_count_that_could_not_be_established_is_not_evidence_of_emptiness(self):
        """`None` is "we could not tell", and a landing page that answers a
        failed read by telling a member nothing is shared with them has turned
        its own bug into their problem."""
        assert (
            web_router._chat_landing_state(role="user", nothing_registered=False, reachable_tables=None, returning=True)
            == "returning"
        )

    def test_every_role_and_visit_combination_resolves_to_a_named_state(self):
        """No cell falls through. Four states, and every input lands in one."""
        named = {"setup", "no_reach", "first", "returning"}
        for role in ("admin", "agent_owner", "user"):
            for empty in (True, False):
                for tables in (0, 7, None):
                    for returning in (True, False):
                        got = web_router._chat_landing_state(
                            role=role,
                            nothing_registered=empty,
                            reachable_tables=tables,
                            returning=returning,
                        )
                        assert got in named, (role, empty, tables, returning, got)


# ---------------------------------------------------------------------------
# Which agent state
# ---------------------------------------------------------------------------


def _item(status: str, name: str = "Revenue Core") -> dict:
    return {"kind": "data_package", "name": name, "status": status}


class TestTheAgentState:
    """Six empties that look identical from the starter list alone.

    An agent nobody finished, an agent whose package was deleted, an agent
    whose credential expired, an agent whose reader lost the grant and an agent
    nobody has written a question for all show no suggestions. The reader can
    only tell which from the reach line, and the reach line can only tell from
    this.
    """

    def test_an_agent_that_declares_no_scope_is_unscoped(self):
        assert web_router._chat_agent_state(declared=0, resolved=0, blocked=[], starters=[]) == "unscoped"

    def test_an_agent_whose_declared_data_no_longer_resolves_is_not_merely_unfinished(self):
        """ "Nothing was ever assigned" would send the owner looking for a step
        they already did."""
        assert web_router._chat_agent_state(declared=2, resolved=0, blocked=[], starters=[]) == "scope_gone"

    def test_a_scope_of_packages_that_hold_nothing_is_scope_empty(self):
        assert (
            web_router._chat_agent_state(declared=1, resolved=1, blocked=[_item("no_tables")], starters=[])
            == "scope_empty"
        )

    def test_a_scope_whose_sources_cannot_be_read_is_degraded(self):
        assert (
            web_router._chat_agent_state(declared=1, resolved=1, blocked=[_item("source_unreadable")], starters=[])
            == "all_blocked"
        )

    def test_a_scope_the_reader_has_lost_their_grant_on_is_revoked(self):
        assert (
            web_router._chat_agent_state(declared=1, resolved=1, blocked=[_item("not_granted")], starters=[])
            == "all_revoked"
        )

    def test_mixed_blocking_reasons_report_the_infrastructure_one(self):
        """A reader who has lost one grant AND whose other source is down is
        told the general fact rather than a compound sentence naming both. The
        specific single-cause lines exist because their action differs; with two
        causes there is no single action to offer."""
        assert (
            web_router._chat_agent_state(
                declared=2,
                resolved=2,
                blocked=[_item("not_granted"), _item("source_unreadable", "Web")],
                starters=[],
            )
            == "all_blocked"
        )

    def test_a_scope_with_something_offerable_is_ready(self):
        assert web_router._chat_agent_state(declared=1, resolved=1, blocked=[], starters=[{"text": "q"}]) == "ready"

    def test_readable_data_with_no_authored_question_is_its_own_state(self):
        """The one empty the reach line cannot explain — the reader can see the
        package names and there is nothing under them. It is also the only one
        an admin fixes by AUTHORING rather than by connecting."""
        assert web_router._chat_agent_state(declared=1, resolved=1, blocked=[], starters=[]) == "unauthored"

    def test_partly_blocked_is_still_ready_when_something_survives(self):
        assert (
            web_router._chat_agent_state(
                declared=2,
                resolved=2,
                blocked=[_item("source_unreadable", "Web")],
                starters=[{"text": "q"}],
            )
            == "ready"
        )


# ---------------------------------------------------------------------------
# The offer rule
# ---------------------------------------------------------------------------


class TestTheOfferRule:
    def test_a_question_needing_a_capability_this_instance_lacks_is_withheld(self):
        starter = web_router._chat_starter("q?", kind="data_package", name="Revenue Core")
        assert starter["requires"] == ["query"]
        assert not web_router._chat_starter_offerable(starter, frozenset({"catalog", "schema"}))

    def test_a_question_whose_capability_is_present_is_offerable(self):
        starter = web_router._chat_starter("q?", kind="data_package", name="Revenue Core")
        assert web_router._chat_starter_offerable(starter, frozenset({"query"}))

    def test_an_unknown_tool_floor_gates_nothing(self):
        """`None` is "the registry could not be read". A landing page that hides
        every suggestion because an import failed has turned its own bug into
        the reader's."""
        starter = web_router._chat_starter("q?", kind="data_package", name="Revenue Core")
        assert web_router._chat_starter_offerable(starter, None)

    def test_every_source_kind_declares_a_requirement(self):
        """The kind implies the capability, so an author cannot forget to
        declare one — and a kind with no entry would silently pass the gate.

        Three produce questions today (a data package's authored
        `example_questions`, and the metric fallback's two capability tiers);
        the other two are kinds an agent's reach can contain that carry no
        authored questions yet. Their entries are here so the first one wired
        in cannot arrive ungated.
        """
        for kind in ("data_package", "metric_value", "metric", "collection", "memory_domain"):
            starter = web_router._chat_starter("q?", kind=kind, name="X")
            assert starter["requires"], kind

    def test_the_instance_tool_floor_carries_what_a_data_question_needs(self):
        """The gate is only meaningful if the ordinary case passes it. `query`
        is in `FOUNDATION_TOOL_NAMES`, which every chat session gets."""
        floor = web_router._chat_tool_floor()
        assert floor is not None
        assert {"query", "glossary_search", "collection_get", "knowledge_search"} <= floor

    def test_four_is_the_cap_and_sources_take_turns(self):
        """Draining each package in turn gave three of four slots to whichever
        package happened to be first and authored the most, so the row
        advertised one dataset instead of the reader's reach."""
        pools = [
            ("Revenue Core", ["r1", "r2", "r3", "r4", "r5"]),
            ("Customer 360", ["c1", "c2"]),
        ]
        out = web_router._chat_round_robin(pools, frozenset({"query"}))
        assert [s["text"] for s in out] == ["r1", "c1", "r2", "c2"]

    def test_a_duplicate_question_authored_twice_is_offered_once(self):
        pools = [("A", ["same"]), ("B", ["same"]), ("C", ["other"])]
        out = web_router._chat_round_robin(pools, frozenset({"query"}))
        assert [s["text"] for s in out] == ["same", "other"]

    def test_blank_authored_entries_are_dropped_not_rendered(self):
        pools = [("A", ["", "   ", "real"])]
        out = web_router._chat_round_robin(pools, frozenset({"query"}))
        assert [s["text"] for s in out] == ["real"]


# ---------------------------------------------------------------------------
# Readiness, per package
# ---------------------------------------------------------------------------


class _PkgRepo:
    def __init__(self, members, pinned):
        self._members, self._pinned = members, pinned

    def list_member_ids_bulk(self):
        return self._members

    def list_connection_ids_bulk(self):
        return self._pinned


class TestPerPackageReadiness:
    """`_chat_ready_packages` is pinned in `test_chat_starter_readiness.py`;
    what is new here is that the WHY survives, because an empty package and a
    broken credential are opposite messages with different fixes."""

    @pytest.fixture
    def status(self, monkeypatch):
        def run(members, pinned, readable):
            import src.repositories as repos

            monkeypatch.setattr(repos, "data_packages_repo", lambda: _PkgRepo(members, pinned))
            monkeypatch.setattr("app.services.admin_dashboard.readable_connection_ids", lambda: set(readable))
            return web_router._chat_package_status()

        return run

    def test_a_readable_package_is_ready(self, status):
        assert status({"p": ["t"]}, {"p": ["c"]}, {"c"}) == {"p": "ready"}

    def test_an_unreadable_source_is_named_as_such(self, status):
        assert status({"p": ["t"]}, {"p": ["c"]}, set()) == {"p": "source_unreadable"}

    def test_a_package_holding_nothing_is_not_reported_as_broken(self, status):
        """It is a plan, not an outage — and "unavailable right now" about a
        package that has never held a table tells the reader to wait for
        something that is not coming."""
        assert status({"p": []}, {}, {"c"}) == {"p": "no_tables"}

    def test_the_ready_set_is_derived_from_the_same_resolution(self, status):
        st = status({"good": ["t"], "bad": ["t"], "empty": []}, {"bad": ["c"]}, set())
        assert web_router._chat_ready_packages(st) == {"good"}


# ---------------------------------------------------------------------------
# End to end over the resolvers
# ---------------------------------------------------------------------------


class _AgentsRepo:
    def __init__(self, rows, scope=None):
        self._rows, self._scope = rows, scope or {}
        self.scope_reads: list[str] = []

    def list_for_user(self, user_id):
        return self._rows

    def get_scope(self, agent_id):
        self.scope_reads.append(agent_id)
        return self._scope.get(agent_id, [])


class _Packages:
    def __init__(self, rows, member_tables=None, hidden=()):
        self._rows = {r["id"]: r for r in rows}
        self._members = member_tables or {}
        #: Ids the bulk `list` omits but `get` still finds — what a row past
        #: the query's LIMIT looks like from the resolver's side.
        self._hidden = set(hidden)
        #: Per-id probes. The agent resolver indexes in bulk and should fall
        #: back to this only for an id the index missed.
        self.gets = 0

    def get(self, pkg_id):
        self.gets += 1
        return self._rows.get(pkg_id)

    def list_member_ids_bulk(self):
        """``{package_id -> [table_id, ...]}`` — the join the stack-membership
        gate reads. Real repo omits empty packages, and so does this."""
        return {k: list(v) for k, v in self._members.items() if v}

    def list_member_table_ids(self, package_ids):
        """Table ids behind a set of packages — what the agent's metric
        fallback gates on. Mirrors the real repo's signature (a set in, a flat
        list out) so a shape mismatch fails here rather than being swallowed
        by the resolver's `except`."""
        out = []
        for pid in package_ids:
            out.extend(self._members.get(pid, []))
        return out

    def list(self, *, search=None, limit=200):
        """The plain chat walks every package; an agent looks its own up by
        id. Both resolvers read the same repo, so the fake answers both.

        The keywords mirror the real repo's — the resolver passes `limit`
        explicitly (the default truncates mid-alphabet on a large instance),
        and a fake that took none turned that into a TypeError swallowed by
        the resolver's own `except`, which reports state `unknown`."""
        return [r for r in list(self._rows.values()) if r["id"] not in self._hidden][:limit]


class _TableRegistry:
    """Only what the metric gate reads: every row, and whether it is pinned to
    a connection. `list_all` is the real method name, so a rename breaks here."""

    def __init__(self, rows):
        self._rows = rows

    def list_all(self):
        return list(self._rows)


class _Nothing:
    def get(self, item_id):
        return None


@pytest.fixture
def reach(monkeypatch):
    """Drive `_chat_agent_reach` over fake registries."""

    def run(
        agent_rows,
        packages,
        *,
        accessible=None,
        status=None,
        scope=None,
        tools=frozenset({"query"}),
        domains=(),
        collections=(),
        grants=None,
        metrics=None,
        member_tables=None,
        hide_from_list=(),
        admins=(),
        granter_reach=None,
    ):
        # Import EVERY module the resolver reaches lazily before patching the
        # factory. `app/api/agents_builder_shared.py` binds `agents_repo` at
        # module level (`from src.repositories import agents_repo`), so a first
        # import taken while the factory is patched captures the fake in that
        # module's namespace for the rest of the session — and `_unique_slug`
        # then calls it from every later agent-creating test in the run, which
        # is how a patch that monkeypatch dutifully undid still broke eight
        # tests two files later.
        import app.api.agents_builder_shared  # noqa: F401
        import app.api.metrics as api_metrics
        import src.rbac as rbac
        import src.repositories as repos

        agents = _AgentsRepo(agent_rows, scope)
        run.agents = agents
        monkeypatch.setattr(repos, "agents_repo", lambda: agents)
        pkg_fake = _Packages(packages, member_tables, hide_from_list)
        run.package_gets = 0
        monkeypatch.setattr(repos, "data_packages_repo", lambda: pkg_fake)
        monkeypatch.setattr(repos, "memory_domains_repo", lambda: _Packages(domains))
        monkeypatch.setattr(repos, "file_corpora_repo", lambda: _Packages(collections))

        # PER RESOURCE TYPE, not one answer for all three. The resolver gates
        # each kind in an agent's scope against its own axis, and a fake that
        # answers the same whatever it is handed is how an ungated kind passes
        # for gated. Both predicates are positional
        # `(identity, resource_type, conn)`, so this reads the second argument
        # the way the real ones do.
        # The READER's own reach. `get_accessible_ids` is what the plain chat
        # gates on and what the agent path consults to tell "you lost this"
        # from "your agent cannot inherit this".
        def _own(user_arg, resource_type=None, conn_arg=None, *a, **k):
            return accessible

        # The AGENT's reach: narrower, per axis, and a DIFFERENT function.
        # Patching only `get_accessible_ids` is how a gate that had silently
        # stopped gating still went green — and answering both from one fake
        # is how the two grant stories became indistinguishable.
        def _agent_axis(identity, resource_type=None, conn_arg=None, *a, **k):
            # IDENTITY-AWARE. A delegated scope row is resolved against its
            # GRANTER, so a fake that answers the same for everyone cannot tell
            # "the granter still has it" from "the granter lost it" — which is
            # the whole of the rule under test.
            if granter_reach is not None and identity in granter_reach:
                return granter_reach[identity]
            if grants is not None and resource_type in grants:
                return grants[resource_type]
            return accessible

        import src.agent_scope_intersection as scope_intersection

        monkeypatch.setattr(rbac, "get_accessible_ids", _own)
        monkeypatch.setattr(scope_intersection, "identity_ids_for_type", _agent_axis)
        monkeypatch.setattr(scope_intersection, "_is_user_admin", lambda uid, *a, **k: uid in set(admins))

        # COUNTED, not just stubbed: the metric list is the same for every
        # agent on a page, so "is it read once per render" is a property worth
        # a test rather than a comment.
        run.metric_reads = 0

        def _metric_repo():
            run.metric_reads += 1
            return _Metrics(metrics or [])

        monkeypatch.setattr(web_router, "metric_repo", _metric_repo)
        monkeypatch.setattr(
            api_metrics,
            "_first_inaccessible_table",
            lambda m, allowed: next(
                (
                    t
                    for t in (m.get("tables") or ([m["table_name"]] if m.get("table_name") else []))
                    if allowed is not None and t not in allowed
                ),
                None,
            ),
        )
        try:
            return web_router._chat_agent_reach({"id": "u1"}, None, conn=None, status=status, tools=tools)
        finally:
            run.package_gets = pkg_fake.gets

    return run


PKG = {
    "id": "p1",
    "name": "Revenue Core",
    "example_questions": ["What was net revenue retention last quarter?"],
}


def _agent(**over):
    row = {
        "id": "a1",
        "slug": "revenue",
        "name": "Revenue",
        "knowledge": json.dumps(["p1"]),
        "plugins": "[]",
    }
    row.update(over)
    return row


class TestWhatAnAgentMayOffer:
    def test_a_ready_scoped_agent_offers_its_packages_questions(self, reach):
        out = reach([_agent()], [PKG], status={"p1": "ready"})
        block = out["revenue"]
        assert block["state"] == "ready"
        assert [s["text"] for s in block["starters"]] == PKG["example_questions"]
        assert block["reach"] == [{"kind": "data_package", "name": "Revenue Core", "status": "ready"}]

    def test_a_package_the_caller_can_no_longer_reach_offers_nothing(self, reach):
        """An agent's declaration is not authority. A package can be un-granted
        after the agent was built, and the runtime intersects the agent's scope
        with the caller's own — so a question from a revoked package is one the
        session would refuse.
        """
        out = reach([_agent()], [PKG], accessible=frozenset(), status={"p1": "ready"})
        block = out["revenue"]
        assert block["starters"] == []
        assert block["state"] == "all_revoked"
        assert block["reach"][0]["status"] == "not_granted"

    def test_an_admin_never_loses_a_grant_they_never_needed(self, reach):
        """`None` from `get_accessible_ids` is god mode, not "reaches
        nothing" — the two are both falsy and mean opposite things."""
        out = reach([_agent()], [PKG], accessible=None, status={"p1": "ready"})
        assert out["revenue"]["state"] == "ready"

    def test_a_package_whose_source_is_down_offers_nothing(self, reach):
        out = reach([_agent()], [PKG], status={"p1": "source_unreadable"})
        block = out["revenue"]
        assert block["starters"] == []
        assert block["state"] == "all_blocked"

    def test_a_package_absent_from_the_status_map_holds_no_tables(self, reach):
        """The map is keyed off `list_member_ids_bulk`, which omits empty
        packages — so a miss is `no_tables`, and defaulting it to "ready" told
        the reader an empty package was fine."""
        out = reach([_agent()], [PKG], status={})
        assert out["revenue"]["state"] == "scope_empty"
        assert out["revenue"]["reach"][0]["status"] == "no_tables"

    def test_a_scope_written_by_the_governance_api_is_read_too(self, reach):
        """`/api/v1/agents` and `agnes agent scope set` write `agent_scope` rows
        and never touch the builder's JSON column. Reading the column alone made
        a governance-scoped agent claim it reached "everything you can reach" —
        the opposite of what the runtime enforces for it — and then offered it
        the caller's whole default set."""
        out = reach(
            [_agent(knowledge="[]")],
            [PKG],
            status={"p1": "ready"},
            scope={"a1": [{"item_type": "data_package", "item_id": "p1"}]},
        )
        block = out["revenue"]
        assert block["scoped"] is True
        assert block["state"] == "ready"
        assert [s["text"] for s in block["starters"]] == PKG["example_questions"]

    def test_an_agent_that_narrows_nothing_declares_no_scope(self, reach):
        out = reach([_agent(knowledge="[]")], [PKG], status={"p1": "ready"})
        block = out["revenue"]
        assert block["scoped"] is False
        assert block["state"] == "unscoped"
        assert block["starters"] == []

    def test_a_deleted_package_is_scope_gone_not_unscoped(self, reach):
        out = reach([_agent(knowledge=json.dumps(["ghost"]))], [PKG], status={"p1": "ready"})
        block = out["revenue"]
        assert block["scoped"] is True
        assert block["state"] == "scope_gone"

    def test_readable_data_with_no_authored_questions_is_unauthored(self, reach):
        out = reach(
            [_agent()],
            [{**PKG, "example_questions": []}],
            status={"p1": "ready"},
        )
        assert out["revenue"]["state"] == "unauthored"

    def test_a_question_this_instance_cannot_run_never_reaches_the_page(self, reach):
        out = reach([_agent()], [PKG], status={"p1": "ready"}, tools=frozenset({"catalog"}))
        block = out["revenue"]
        assert block["starters"] == []
        assert block["state"] == "unauthored", (
            "a question withheld by the capability gate must not read as a "
            "broken source — nothing is wrong with the data"
        )

    def test_the_agents_own_skills_are_reported_when_it_narrows_them(self, reach):
        out = reach(
            [_agent(plugins=json.dumps(["agnes-builtin/agnes-analyst", "store/forecasting"]))],
            [PKG],
            status={"p1": "ready"},
        )
        assert out["revenue"]["skills"] == ["agnes-analyst", "forecasting"]

    def test_an_agent_that_narrows_no_skills_reports_none(self, reach):
        """An empty list is how the client knows to say nothing rather than
        "0 skills" — a claim about a restriction that does not exist."""
        out = reach([_agent()], [PKG], status={"p1": "ready"})
        assert out["revenue"]["skills"] == []

    def test_every_block_has_the_same_shape(self, reach):
        out = reach(
            [_agent(), _agent(id="a2", slug="other", knowledge="[]")],
            [PKG],
            status={"p1": "ready"},
        )
        for block in out.values():
            assert set(block) == {
                "reach",
                "skills",
                "starters",
                "scoped",
                "state",
                "blocked",
                "reach_more",
                "skills_more",
            }

    def test_a_registry_that_cannot_be_read_leaves_the_landing_standing(self, reach, monkeypatch):
        import src.repositories as repos

        def _boom():
            raise RuntimeError("registry down")

        monkeypatch.setattr(repos, "agents_repo", _boom)
        assert web_router._chat_agent_reach({"id": "u1"}, None) == {}


class TestTensOfBuckets:
    """The cap, and the fact that a capped answer must say so.

    An agent pointed at tens of buckets resolved twelve of them and reported
    twelve: the page named twelve, never mentioned the rest, and the skills
    row's own "+N" was computed from the truncated list. A landing render must
    not cost one registry read per bucket an admin ever attached — but a cap
    nobody is told about is a different thing from a cap.
    """

    def _many(self, n: int) -> tuple:
        pkgs = [{"id": f"p{i}", "name": f"Bucket {i:02d}", "example_questions": [f"q{i}?"]} for i in range(n)]
        return [_agent(knowledge=json.dumps([p["id"] for p in pkgs]))], pkgs

    def test_the_line_names_a_few_and_counts_the_rest(self, reach):
        rows, pkgs = self._many(25)
        block = reach(rows, pkgs, status={p["id"]: "ready" for p in pkgs})["revenue"]
        assert len(block["reach"]) == web_router.CHAT_REACH_NAME_CAP
        assert block["reach_more"] == 25 - web_router.CHAT_REACH_NAME_CAP, (
            "the remainder is counted off the DECLARED total, so the ids past the resolution cap are included"
        )
        assert block["state"] == "ready"

    def test_the_skills_remainder_is_counted_off_the_declaration(self, reach):
        rows, pkgs = self._many(1)
        rows[0]["plugins"] = json.dumps([f"m/skill-{i:02d}" for i in range(15)])
        block = reach(rows, pkgs, status={"p0": "ready"})["revenue"]
        assert len(block["skills"]) == web_router.CHAT_SKILL_NAME_CAP
        assert block["skills_more"] == 15 - web_router.CHAT_SKILL_NAME_CAP

    def test_starters_stay_capped_at_four_across_any_number_of_buckets(self, reach):
        rows, pkgs = self._many(25)
        block = reach(rows, pkgs, status={p["id"]: "ready" for p in pkgs})["revenue"]
        assert len(block["starters"]) == 4

    def test_a_partial_look_never_claims_everything_is_broken(self, reach):
        """`scope_gone` and the all-blocked states each say "everything this
        agent has is unusable". Past the resolution cap we stopped looking, so
        an agent whose resolved prefix happens to be blocked must not report
        that the rest is too."""
        n = web_router.CHAT_AGENT_RESOLVE_CAP + 6
        rows, pkgs = self._many(n)
        block = reach(rows, pkgs, status={p["id"]: "source_unreadable" for p in pkgs})["revenue"]
        assert block["state"] in {"ready", "unauthored"}, block["state"]
        assert block["state"] != "all_blocked"

    def test_an_uncapped_agent_still_reports_the_total_it_can_see(self, reach):
        rows, pkgs = self._many(3)
        block = reach(rows, pkgs, status={p["id"]: "ready" for p in pkgs})["revenue"]
        assert len(block["reach"]) == 3
        assert block["reach_more"] == 0


def test_an_agents_scope_is_read_at_most_once_per_render(reach):
    """Both hydration helpers need the `agent_scope` rows and each used to
    fetch its own, so an owner with ten agents paid up to twenty reads for ten
    answers — on every /chat render."""
    reach(
        [_agent(knowledge="[]", plugins="[]")],
        [PKG],
        status={"p1": "ready"},
        scope={"a1": [{"item_type": "data_package", "item_id": "p1"}]},
    )
    assert reach.agents.scope_reads == ["a1"], reach.agents.scope_reads


# ---------------------------------------------------------------------------
# Questions derived from a canonical metric definition
# ---------------------------------------------------------------------------


MRR = {
    "name": "mrr",
    "display_name": "Monthly Recurring Revenue",
    "grain": "monthly",
    "time_column": "billing_date",
    "dimensions": ["plan_type", "region"],
    "tables": ["subscriptions"],
}


class TestWhatAMetricDefinitionCanBeAskedFor:
    """The answer to "what do we suggest when nobody authored anything".

    `example_questions` had no authoring surface in the product when this was
    written — the only writers were `POST`/`PUT /api/data-packages` — so an
    instance where nobody had used the API had none, which makes this the
    DEFAULT path rather than a fallback. There is a field in the package
    builder now, but that only changes how a package GETS a question; every
    package that still has none lands here. It used to offer one question per metric, about the definition
    ("How is Monthly Recurring Revenue defined here?"): answerable, specific,
    and still asking about a word on a page the reader came to ask about their
    business with.

    A definition carries a grain, a time column, the dimensions it is valid to
    cut by and the SQL that computes it — enough for a question about the
    NUMBER. These pin the shapes, and pin that nothing outside the declaration
    is invented.
    """

    def test_a_timed_metric_leads_with_its_trend(self):
        qs = web_router._chat_metric_questions(MRR)
        assert qs[0] == "How has Monthly Recurring Revenue changed over the last 12 months?"

    def test_the_window_follows_the_declared_grain(self):
        """One window per grain: a daily metric asked about 12 months returns
        365 points nobody reads."""
        got = {
            g: web_router._chat_metric_questions({**MRR, "grain": g})[0]
            for g in ("daily", "weekly", "monthly", "quarterly", "yearly")
        }
        assert "last 30 days" in got["daily"]
        assert "last 12 weeks" in got["weekly"]
        assert "last 12 months" in got["monthly"]
        assert "last 8 quarters" in got["quarterly"]
        assert "last 5 years" in got["yearly"]

    def test_it_asks_for_the_last_COMPLETE_period_not_this_one(self):
        """ "What was MRR this month" invites a number that is real, partial
        and read as final."""
        qs = web_router._chat_metric_questions(MRR)
        assert "What was Monthly Recurring Revenue last month?" in qs
        assert not any("this month" in q for q in qs)

    def test_breakdowns_come_only_from_the_declared_dimensions(self):
        qs = web_router._chat_metric_questions(MRR)
        assert "How does Monthly Recurring Revenue break down by plan type?" in qs
        assert "How does Monthly Recurring Revenue break down by region?" in qs
        # `plan_type` is a column name; the question is prose.
        assert not any("plan_type" in q for q in qs)

    def test_a_metric_with_six_dimensions_does_not_own_the_row(self):
        qs = web_router._chat_metric_questions({**MRR, "dimensions": ["a", "b", "c", "d", "e", "f"]})
        assert len([q for q in qs if "break down by" in q]) == 2

    def test_an_untimed_metric_falls_to_its_dimensions(self):
        qs = web_router._chat_metric_questions({**MRR, "time_column": None})
        assert qs[0] == "How does Monthly Recurring Revenue break down by plan type?"
        assert not any("changed over" in q for q in qs)

    def test_a_grain_nobody_recognises_is_not_guessed_at(self):
        """An unknown grain means the window would be invented, and a metric
        whose declaration we cannot read is exactly where not to improvise."""
        qs = web_router._chat_metric_questions({**MRR, "grain": "fortnightly"})
        assert not any("changed over" in q or "last " in q for q in qs)
        assert qs == [
            "How does Monthly Recurring Revenue break down by plan type?",
            "How does Monthly Recurring Revenue break down by region?",
        ]

    def test_a_bare_metric_can_still_be_asked_its_value(self):
        qs = web_router._chat_metric_questions({"display_name": "Active Seats", "tables": ["seats"]})
        assert qs == ["What is Active Seats right now?"]

    def test_a_nameless_metric_produces_nothing(self):
        assert web_router._chat_metric_questions({"tables": ["x"]}) == []

    def test_a_json_string_of_dimensions_is_parsed_not_dropped(self):
        """Both backends store an array and both drivers decode it to a list
        (checked in review — an earlier comment here claimed Postgres used
        `JSONB`, and it does not). This pins the defensive branch anyway: a
        writer that stores the column as JSON text must not silently lose
        every breakdown question."""
        qs = web_router._chat_metric_questions({**MRR, "dimensions": '["plan_type"]'})
        assert "How does Monthly Recurring Revenue break down by plan type?" in qs

    def test_junk_in_the_dimensions_column_is_dropped_not_rendered(self):
        qs = web_router._chat_metric_questions({**MRR, "dimensions": ["", None, "plan_type", "plan_type"]})
        assert len([q for q in qs if "break down by" in q]) == 1

    def test_a_value_question_needs_the_query_tool_as_well_as_the_glossary(self):
        """It looks the definition up and then RUNS its SQL. The definition
        question needs only the lookup, which is why they are separate kinds:
        an instance with no query tool keeps the second tier."""
        value = web_router._chat_starter("q?", kind="metric_value", name="MRR")
        assert set(value["requires"]) == {"glossary_search", "query"}
        assert web_router._chat_starter_offerable(value, frozenset({"glossary_search", "query"}))
        assert not web_router._chat_starter_offerable(value, frozenset({"glossary_search"}))
        definition = web_router._chat_starter("q?", kind="metric", name="MRR")
        assert web_router._chat_starter_offerable(definition, frozenset({"glossary_search"}))


@pytest.fixture
def plain(monkeypatch):
    """Drive `_chat_default_starters` — the block the landing shows when no
    agent is selected, which is what a reader sees first."""

    def run(
        packages,
        metrics,
        *,
        tools=frozenset({"query", "glossary_search"}),
        accessible=frozenset({"p1"}),
        all_tables=("subscriptions",),
        unreadable=(),
        queryable=None,
        members=None,
    ):
        import app.api.metrics as api_metrics
        import app.services.admin_dashboard as admin_dash
        import src.rbac as rbac
        import src.repositories as repos

        monkeypatch.setattr(repos, "data_packages_repo", lambda: _Packages(packages))
        monkeypatch.setattr(web_router, "metric_repo", lambda: _Metrics(metrics))
        # `None` is god mode, so every metric's tables are reachable — the
        # grant gate has its own tests; this fixture is about the questions.
        # `None` is god mode; a set is the caller's EFFECTIVE stack, which is
        # what a classic-membership grant does not by itself put a table into.
        monkeypatch.setattr(rbac, "get_accessible_tables", lambda *a, **k: queryable)
        # Default membership: every package holds the instance's tables. The
        # stack gate asks "does this package hold a table the caller can
        # query", so a fake that declared no membership would read as "no" for
        # everything and silently empty every older test in this file.
        _members = members if members is not None else {p["id"]: list(all_tables) for p in packages}
        monkeypatch.setattr(repos, "data_packages_repo", lambda: _Packages(packages, _members))
        # The readiness half of the metric gate. `unreadable` names table ids
        # whose source cannot authenticate; the registry rows and the readable
        # connection set are what the resolver builds that from.
        monkeypatch.setattr(
            repos,
            "table_registry_repo",
            lambda: _TableRegistry(
                [{"id": t, "connection_id": ("c_dead" if t in unreadable else None)} for t in (all_tables or [])]
            ),
        )
        monkeypatch.setattr(admin_dash, "readable_connection_ids", lambda: {"c_live"})
        monkeypatch.setattr(
            api_metrics,
            "_first_inaccessible_table",
            lambda m, allowed: next(
                (
                    t
                    for t in (m.get("tables") or ([m["table_name"]] if m.get("table_name") else []))
                    if allowed is not None and t not in allowed
                ),
                None,
            ),
        )
        return web_router._chat_default_starters(None, {"id": "u1"}, None, tools=tools, accessible=accessible)

    return run


class _Metrics:
    def __init__(self, rows):
        self._rows = rows

    def list(self):
        return list(self._rows)


class TestWhatTheFirstScreenOffersWhenNobodyAuthoredAnything:
    def test_it_offers_the_numbers_not_the_definitions(self, plain):
        out = plain([], [MRR])
        texts = [s["text"] for s in out["starters"]]
        assert texts[0] == "How has Monthly Recurring Revenue changed over the last 12 months?"
        assert not any("defined here" in t for t in texts)
        assert out["state"] == "ready", "questions were offered, so this is not an empty state"

    def test_four_metrics_give_four_different_numbers(self, plain):
        out = plain(
            [],
            [
                {**MRR, "display_name": n, "name": n}
                for n in ("Monthly Recurring Revenue", "Churn Rate", "Active Seats", "Gross Margin")
            ],
        )
        leads = [s["source"]["name"] for s in out["starters"]]
        assert leads == ["Monthly Recurring Revenue", "Churn Rate", "Active Seats", "Gross Margin"], (
            "one metric took slots that belonged to the reader's other numbers"
        )

    def test_one_metric_fills_the_row_from_its_own_list(self, plain):
        out = plain([], [MRR])
        assert len(out["starters"]) == 4
        assert len({s["text"] for s in out["starters"]}) == 4

    def test_an_authored_question_still_wins(self, plain):
        """A person who wrote a question knows something the schema does not.
        Derivation is the floor, not a replacement."""
        out = plain([{**PKG, "example_questions": ["Which accounts churned after the price change?"]}], [MRR])
        assert [s["text"] for s in out["starters"]] == ["Which accounts churned after the price change?"]

    def test_without_a_query_tool_the_definitions_are_what_is_left(self, plain):
        out = plain([], [MRR], tools=frozenset({"glossary_search"}))
        assert [s["text"] for s in out["starters"]] == [
            "How is Monthly Recurring Revenue defined here, and how is it calculated?"
        ]

    def test_with_neither_tool_nothing_is_offered(self, plain):
        out = plain([], [MRR], tools=frozenset({"catalog"}))
        assert out["starters"] == []

    def test_no_metrics_and_no_questions_is_still_unauthored(self, plain):
        """The honest dead end — and the one an authoring surface fixes."""
        out = plain([{**PKG, "example_questions": []}], [])
        assert out["starters"] == []
        assert out["state"] == "unauthored"


class TestWhichFourMetricsGetTheSlots:
    """With eleven metrics and four slots, the ORDER is the whole decision.

    Unsorted it was `metric_definitions` order — alphabetical by name — so an
    instance whose one fully-declared metric happened to start with M showed
    four "What is <X> right now?" questions from the As and never mentioned
    it. Found on the seeded preview, where every metric row has a grain and
    nothing else.
    """

    BARE = {"display_name": "Activation Rate", "name": "activation", "grain": "monthly"}
    DIMS = {"display_name": "Gross Margin", "name": "margin", "dimensions": ["region"]}

    def test_a_declaration_that_supports_a_trend_ranks_first(self):
        assert web_router._chat_metric_rank(MRR) == 0
        assert web_router._chat_metric_rank(self.DIMS) == 1
        assert web_router._chat_metric_rank(self.BARE) == 2

    def test_a_grain_with_no_time_column_is_not_a_trend(self):
        """The shape the seeded instance is actually in: `grain: monthly` and
        `time_column: NULL`. There is nothing to trend over."""
        assert web_router._chat_metric_rank({**MRR, "time_column": None}) != 0

    def test_the_richest_metric_reaches_the_row_from_behind_the_alphabet(self, plain):
        out = plain([], [self.BARE, self.DIMS, MRR])
        assert [s["text"] for s in out["starters"]][0] == (
            "How has Monthly Recurring Revenue changed over the last 12 months?"
        )

    def test_ties_keep_the_order_they_arrived_in(self, plain):
        """Stable between visits: nothing here ranks one business metric above
        another, so a tie must not reshuffle."""
        rows = [{**self.BARE, "display_name": n, "name": n} for n in ("A", "B", "C", "D")]
        out = plain([], rows)
        assert [s["source"]["name"] for s in out["starters"]] == ["A", "B", "C", "D"]


class TestTheOtherTwoKindsAScopeCanName:
    """An agent's scope can name a data package, a memory domain OR a
    collection. All three are grant-scoped, and the runtime intersects all
    three with the owner's own grants
    (`src/agent_scope_intersection.py`) — so the reach line has to gate all
    three too.

    It gated the first only. A collection or memory domain the caller had
    since lost was still named, and still marked ready, which is the one claim
    this page exists to stop making. Found in review rather than by a test,
    because the fixture for this resolver stubbed both registries to return
    nothing and neither branch ever ran.
    """

    DOMAIN = {"id": "d1", "name": "Support Playbooks"}
    CORPUS = {"id": "c1", "name": "Board Decks"}

    def _agent(self, *ids):
        return _agent(knowledge=json.dumps(list(ids)))

    def test_a_collection_the_caller_can_reach_is_named_and_ready(self, reach):
        out = reach(
            [self._agent("c1")],
            [],
            collections=[self.CORPUS],
            grants={"collection": frozenset({"c1"})},
        )
        assert out["revenue"]["reach"] == [{"kind": "collection", "name": "Board Decks", "status": "ready"}]

    def test_a_collection_the_caller_has_LOST_is_marked_revoked(self, reach):
        out = reach(
            [self._agent("c1")],
            [],
            collections=[self.CORPUS],
            # Gone from BOTH: the reader's own reach and the agent's. (Lost
            # from the agent's alone is the other sentence — see
            # `TestTheAgentCannotInheritWhatTheReaderHolds`.)
            grants={"collection": frozenset()},
            accessible=frozenset(),
        )
        assert out["revenue"]["reach"] == [{"kind": "collection", "name": "Board Decks", "status": "not_granted"}]
        # …and it is the agent's whole scope, so the hero says so rather than
        # naming a source that is fine.
        assert out["revenue"]["state"] == "all_revoked"

    def test_a_memory_domain_is_gated_the_same_way(self, reach):
        out = reach(
            [self._agent("d1")],
            [],
            domains=[self.DOMAIN],
            grants={"memory_domain": frozenset()},
            accessible=frozenset(),
        )
        assert out["revenue"]["reach"][0]["status"] == "not_granted"

    def test_each_kind_is_gated_against_its_OWN_grants(self, reach):
        """The failure this shape exists to catch: one accessible set applied
        to every type. Here the caller keeps the collection and has lost the
        domain, and a resolver that asked once cannot tell them apart."""
        out = reach(
            [self._agent("c1", "d1")],
            [],
            domains=[self.DOMAIN],
            collections=[self.CORPUS],
            grants={"collection": frozenset({"c1"}), "memory_domain": frozenset()},
            accessible=frozenset(),
        )
        by_name = {i["name"]: i["status"] for i in out["revenue"]["reach"]}
        assert by_name == {"Board Decks": "ready", "Support Playbooks": "not_granted"}

    def test_god_mode_gates_nothing(self, reach):
        """`None` is an admin (and also a read that failed). Same three-valued
        convention as the package gate: it must not accuse a working grant."""
        out = reach(
            [self._agent("c1")],
            [],
            collections=[self.CORPUS],
            grants={"collection": None},
        )
        assert out["revenue"]["reach"][0]["status"] == "ready"


class TestGateTwoMeasuresWhatTheRuntimeWillEnforce:
    """WHICH predicate answers "can the caller reach this" is the whole gate.

    `get_accessible_ids` is not it for an agent, and the difference is not
    academic — it is three separate ways to offer a question the session then
    refuses (see `_chat_agent_axis_reach`). Authority for an agent is
    `identity_ids_for_type`: god-mode-free, stack-intersected for a data
    package, and inclusive of collections the caller created.

    The sharpest case is the first. An admin builds an agent over a package
    no group of theirs was ever granted: `get_accessible_ids` answers `None`
    (god mode, gate off) and the page offered its questions, while
    `resolve_agent_authority` gives that agent an empty package set and the
    turn can read nothing.
    """

    def test_an_admin_owned_agent_is_gated_on_explicit_grants_not_god_mode(self, reach):
        """`None` from the agent axis means the READ FAILED, and nothing else
        — so the fixture's admin case has to arrive as an explicit set."""
        out = reach(
            [_agent()],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": frozenset()},
        )
        block = out["revenue"]
        # The reader keeps god mode (`accessible` defaults to `None`), so this
        # is the inheritance gap rather than a revocation — the distinction
        # `TestTheAgentCannotInheritWhatTheReaderHolds` pins. What matters
        # here is that the gate FIRED at all.
        assert block["reach"][0]["status"] == "not_agent_granted"
        assert block["starters"] == [], "an agent whose runtime authority is empty was offered its package's questions"
        assert block["state"] == "all_revoked"

    def test_the_caller_reaching_it_still_offers_the_questions(self, reach):
        out = reach(
            [_agent()],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": frozenset({"p1"})},
        )
        assert out["revenue"]["state"] == "ready"
        assert out["revenue"]["starters"]

    def test_a_failed_read_gates_nothing(self, reach):
        """The one three-valued convention on this page: `None` is "could not
        tell", and it must not accuse a working grant."""
        out = reach(
            [_agent()],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": None},
        )
        assert out["revenue"]["reach"][0]["status"] == "ready"


class TestAnAgentNarrowedToSomethingThisPageCannotName:
    """`knowledge` is three item types; a scope is seven.

    `/api/v1/agents` and `agnes agent scope set` also take `--table` and
    `--connection` (`_ITEM_TYPES` in `app/api/agents_admin.py`), and the
    builder's hydrator only fills the three the builder writes
    (`_KNOWLEDGE_ITEM_TYPES`). So an agent restricted to three raw tables
    hydrated to an empty knowledge list, which this resolver read as "declares
    no scope" — and the page then told the reader it reached "Everything you
    can reach" and offered it the caller's entire default starter set.

    Found in review. The modes are on the agent row, so recognising it costs
    no read; what it cannot do is name the tables.
    """

    def test_a_table_scoped_agent_does_not_claim_to_reach_everything(self, reach):
        out = reach([_agent(knowledge="[]", tables_mode="selected")], [PKG])
        block = out["revenue"]
        assert block["scoped"] is True, "it would inherit the default block's reach line"
        assert block["state"] == "scope_opaque"

    def test_and_is_offered_no_questions(self, reach):
        """The dangerous half: the questions belong to packages the agent was
        deliberately NOT given."""
        out = reach([_agent(knowledge="[]", tables_mode="selected")], [PKG], status={"p1": "ready"})
        assert out["revenue"]["starters"] == []

    def test_a_connection_scoped_agent_is_NOT_the_same_case(self, reach):
        """`connections_mode` narrows per-user MCP connections at a different
        seam and is deliberately absent from the table-authority mapping in
        `src/agent_scope_intersection.py`, so an agent with `tables_mode: all`
        and selected connections reaches exactly what its owner reaches.
        Treating it as opaque withheld every starter it could answer."""
        out = reach([_agent(knowledge="[]", connections_mode="selected")], [PKG])
        assert out["revenue"]["scoped"] is False
        assert out["revenue"]["state"] == "unscoped"

    def test_an_agent_that_narrows_NOTHING_still_reaches_everything(self, reach):
        """`tables_mode: all` is the passthrough agent, and "everything you
        can reach" is true of it. This is the line the new state must not
        cross — most agents are this one."""
        out = reach([_agent(knowledge="[]", tables_mode="all")], [PKG])
        assert out["revenue"]["scoped"] is False
        assert out["revenue"]["state"] == "unscoped"

    def test_a_narrowed_agent_that_DOES_name_a_package_is_unaffected(self, reach):
        out = reach([_agent(tables_mode="selected")], [PKG], status={"p1": "ready"})
        assert out["revenue"]["state"] == "ready"
        assert out["revenue"]["reach"][0]["name"] == "Revenue Core"


class TestTheAgentCannotInheritWhatTheReaderHolds:
    """Two grant stories, and only one of them is a loss.

    An agent's authority is its owner's group grants intersected with their
    stack, with no admin short-circuit. So an admin who builds an agent over a
    package no group of theirs holds — and a member in classic membership mode
    who never subscribed to an available one — keep their own access while
    their agent has none.

    Withholding the questions is right either way: the turn would refuse them.
    Calling it a revocation is not, and that is what the page did until review
    put the stricter gate in and the seeded demo started telling its admin
    they had lost four packages they could open in the Library.
    """

    def test_reachable_by_the_reader_and_not_by_the_agent(self, reach):
        out = reach(
            [_agent()],
            [PKG],
            status={"p1": "ready"},
            # The agent axis says no, the reader's own axis says yes.
            grants={"data_package": frozenset()},
            accessible=frozenset({"p1"}),
        )
        block = out["revenue"]
        assert block["reach"][0]["status"] == "not_agent_granted"
        assert block["starters"] == [], "the turn would refuse them either way"
        assert block["state"] == "all_revoked"

    def test_a_reader_who_lost_it_too_is_still_a_revocation(self, reach):
        out = reach(
            [_agent()],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": frozenset()},
            accessible=frozenset(),
        )
        assert out["revenue"]["reach"][0]["status"] == "not_granted"

    def test_an_admin_reader_god_mode_reads_as_not_inherited(self, reach):
        """`accessible is None` is god mode on the reader's own axis — they
        hold everything, so anything their agent cannot reach is the
        inheritance gap rather than a loss."""
        out = reach(
            [_agent()],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": frozenset()},
            accessible=None,
        )
        assert out["revenue"]["reach"][0]["status"] == "not_agent_granted"


class TestADelegatedGrantIsNotCalledUnreachable:
    """A scope row carries WHO granted it, and the runtime resolves the row
    against that identity — a distinct admin's grant is accepted
    unconditioned, and any other distinct granter's when the item is in their
    reach (`_resolve_selected`).

    The landing computed one owner-only set and applied it to every row, so a
    package an admin had granted to somebody else's agent — which the runtime
    accepts and a turn can query — was reported as data the agent cannot
    reach. Caught in review on #2389; it is the mirror of the over-offering bug
    the stricter gate fixed, and the cheaper direction to be wrong in, which
    is why it survived the earlier round.
    """

    def _row(self, **over):
        row = _agent(knowledge="[]", owner_user_id="u1")
        row.update(over)
        return row

    def test_a_row_granted_by_someone_else_is_left_alone(self, reach):
        out = reach(
            [self._row()],
            [PKG],
            status={"p1": "ready"},
            # The owner reaches nothing; the grant came from an admin.
            grants={"data_package": frozenset()},
            admins=("admin-9",),
            scope={"a1": [{"item_type": "data_package", "item_id": "p1", "granted_by": "admin-9"}]},
        )
        block = out["revenue"]
        assert block["reach"][0]["status"] == "ready"
        assert block["starters"], "a package the runtime accepts lost its questions"
        assert block["state"] == "ready"

    def test_a_self_granted_row_is_still_gated(self, reach):
        """`granted_by` equal to the owner is not a distinct granter — it is
        the same person the row is being narrowed against (SR-1)."""
        out = reach(
            [self._row()],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": frozenset()},
            scope={"a1": [{"item_type": "data_package", "item_id": "p1", "granted_by": "u1"}]},
        )
        assert out["revenue"]["reach"][0]["status"] != "ready"

    def test_a_row_with_no_granter_is_still_gated(self, reach):
        """The DuckDB backend always reports `granted_by` as `None`, and a
        builder-written scope has no granter either. Both must keep the gate."""
        out = reach(
            [self._row()],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": frozenset()},
            scope={"a1": [{"item_type": "data_package", "item_id": "p1", "granted_by": None}]},
        )
        assert out["revenue"]["reach"][0]["status"] != "ready"

    def test_the_granter_read_is_not_paid_for_a_reachable_item(self, reach):
        """It answers only a question the gate is about to answer wrongly, so
        an agent whose items are all fine must pay NO scope read — the N+1 a
        previous review removed.

        Both axes are declared here, which is what makes the assertion mean
        something: with an empty axis the hydrator reads the rows anyway and
        this would pass for the wrong reason."""
        out = reach(
            [_agent(owner_user_id="u1", plugins='["plg_1"]')],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": frozenset({"p1"})},
        )
        assert out["revenue"]["state"] == "ready"
        assert reach.agents.scope_reads == [], "the scope rows were read for an agent that needed none"

    def test_and_the_cached_rows_are_reused_when_it_IS_paid(self, reach):
        """One read per agent, not one per blocked item."""
        out = reach(
            [self._row(knowledge=json.dumps(["p1", "p2"]))],
            [PKG, {**PKG, "id": "p2", "name": "Customer 360"}],
            status={"p1": "ready", "p2": "ready"},
            grants={"data_package": frozenset()},
            scope={"a1": [{"item_type": "data_package", "item_id": "p1", "granted_by": None}]},
        )
        assert out["revenue"]["reach"][0]["status"] != "ready"
        assert reach.agents.scope_reads.count("a1") == 1


class TestWhenTheGrantReadFails:
    """A lookup that raised must not be mistaken for god mode.

    Both meanings shared `None`, and `None` is "every package, no filter". So a
    vault blip or a closed connection did not degrade the page — it OPENED it,
    and handed a member the authored questions of every package on the
    instance. Those questions are content: "Which accounts churned after the
    price change?" names the business back to whoever is reading.

    The two consumers answer the failure differently ON PURPOSE, so both
    directions are pinned here.
    """

    def test_a_raised_lookup_is_not_reported_as_god_mode(self, monkeypatch):
        import src.rbac as rbac

        def _boom(*a, **k):
            raise RuntimeError("system db is closed")

        monkeypatch.setattr(rbac, "get_accessible_ids", _boom)
        got = web_router._chat_accessible_packages(user={"id": "u1"}, conn=None)
        assert got is web_router._CHAT_REACH_UNKNOWN
        assert got is not None, "`None` means every package — the failure must not borrow it"

    def test_the_plain_chats_questions_are_withheld(self, plain):
        out = plain(
            [{**PKG, "example_questions": ["Which accounts churned after the price change?"]}],
            [MRR],
            accessible=web_router._CHAT_REACH_UNKNOWN,
        )
        assert out["starters"] == []
        assert out["state"] == "unknown"

    def test_no_authored_question_survives_into_the_block(self, plain):
        """Belt and braces: assert on the TEXT, not just the count, because the
        disclosure is the words themselves."""
        secret = "Which accounts churned after the price change?"
        out = plain(
            [{**PKG, "example_questions": [secret]}],
            [MRR],
            accessible=web_router._CHAT_REACH_UNKNOWN,
        )
        assert secret not in json.dumps(out)

    def test_a_verified_empty_reach_is_still_distinct_from_a_failure(self, plain):
        """An empty set is an ANSWER — the reader reaches nothing — and it keeps
        the metric fallback, which is gated on tables rather than packages."""
        out = plain([{**PKG, "example_questions": ["hidden"]}], [MRR], accessible=frozenset())
        assert out["state"] != "unknown"
        assert "hidden" not in json.dumps(out)

    def test_the_agent_reach_line_keeps_its_posture(self, monkeypatch):
        """Deliberately the other answer. Here the gate's output is a sentence
        about the reader's own access, so withholding renders as "you no longer
        have access to…" — a failed read must not tell someone their grant was
        revoked."""
        import app.api.agents_builder_shared  # noqa: F401
        import src.agent_scope_intersection as scope_intersection
        import src.rbac as rbac
        import src.repositories as repos

        pkg = {**PKG, "id": "p1", "name": "Revenue Core", "example_questions": ["Where is revenue going?"]}
        monkeypatch.setattr(
            repos, "agents_repo", lambda: _AgentsRepo([{"id": "ag1", "slug": "rev", "name": "Rev"}], {"ag1": []})
        )
        monkeypatch.setattr(repos, "data_packages_repo", lambda: _Packages([pkg]))
        monkeypatch.setattr(repos, "memory_domains_repo", lambda: _Nothing())
        monkeypatch.setattr(repos, "file_corpora_repo", lambda: _Nothing())

        def _boom(*a, **k):
            raise RuntimeError("system db is closed")

        monkeypatch.setattr(rbac, "get_accessible_ids", _boom)
        monkeypatch.setattr(scope_intersection, "identity_ids_for_type", lambda *a, **k: None)
        out = web_router._chat_agent_reach({"id": "u1"}, None, conn=None, tools=frozenset({"query"}))
        assert out, "a failed reader-reach read must not take the agent blocks down with it"
        assert all(b.get("state") != "all_revoked" for b in out.values()), (
            "a read that failed was rendered as a revocation"
        )


class TestAScopedAgentGetsTheDerivedFallbackToo:
    """`unauthored` under an agent was a dead end the product could fill.

    The derivation existed — questions built from the canonical metric
    definitions — but it was wired only into the plain chat. So an agent
    pointed at readable data on an instance with metrics over that data said
    "No suggested questions for this data", which is not what the feature
    promises: either an admin wrote one, or one is derived from what the agent
    reaches.

    The four states that SHOULD stay empty are pinned below, because the rule
    the whole page is built on is never offering what the agent cannot answer.
    """

    def test_readable_data_with_no_authored_question_gets_metric_questions(self, reach):
        out = reach(
            [{"id": "ag1", "slug": "rev", "name": "Rev", "knowledge": json.dumps(["p1"])}],
            [{**PKG, "id": "p1", "name": "Revenue Core", "example_questions": []}],
            accessible={"p1"},
            status={"p1": "ready"},
            metrics=[MRR],
            tools=frozenset({"query", "glossary_search"}),
            member_tables={"p1": ["subscriptions"]},
        )
        block = out["rev"]
        assert block["starters"], "an agent over readable data offered nothing"
        assert block["starters"][0]["source"]["kind"] == "metric_value"
        assert block["state"] == "ready", "it can answer, so it is not `unauthored`"

    def test_an_authored_question_still_wins(self, reach):
        """Derivation is the floor. A written question is someone knowing
        something the schema does not, and must never be outranked."""
        out = reach(
            [{"id": "ag1", "slug": "rev", "name": "Rev", "knowledge": json.dumps(["p1"])}],
            [
                {
                    **PKG,
                    "id": "p1",
                    "name": "Revenue Core",
                    "example_questions": ["Which accounts churned after the price change?"],
                }
            ],
            accessible={"p1"},
            status={"p1": "ready"},
            metrics=[MRR],
            tools=frozenset({"query", "glossary_search"}),
            member_tables={"p1": ["subscriptions"]},
        )
        texts = [s["text"] for s in out["rev"]["starters"]]
        assert texts == ["Which accounts churned after the price change?"]

    def test_a_metric_over_tables_the_agent_cannot_reach_is_withheld(self, reach):
        """The agent's OWN tables are the gate, not the caller's. A metric
        defined over something outside its scope is not its to offer."""
        out = reach(
            [{"id": "ag1", "slug": "rev", "name": "Rev", "knowledge": json.dumps(["p1"])}],
            [{**PKG, "id": "p1", "name": "Revenue Core", "example_questions": []}],
            accessible={"p1"},
            status={"p1": "ready"},
            metrics=[MRR],
            tools=frozenset({"query", "glossary_search"}),
            member_tables={"p1": ["some_other_table"]},
        )
        assert out["rev"]["starters"] == []
        assert out["rev"]["state"] == "unauthored"

    @pytest.mark.parametrize(
        "status_map,expected",
        [
            ({"p1": "no_tables"}, "scope_empty"),
            ({"p1": "source_unreadable"}, "all_blocked"),
        ],
    )
    def test_an_unusable_scope_is_still_offered_nothing(self, reach, status_map, expected):
        """The fallback must not leak past gate 3. An empty package has nothing
        to ask about and a dead source cannot answer, metrics or no metrics."""
        out = reach(
            [{"id": "ag1", "slug": "rev", "name": "Rev", "knowledge": json.dumps(["p1"])}],
            [{**PKG, "id": "p1", "name": "Revenue Core", "example_questions": []}],
            accessible={"p1"},
            status=status_map,
            metrics=[MRR],
            tools=frozenset({"query", "glossary_search"}),
            member_tables={"p1": ["subscriptions"]},
        )
        assert out["rev"]["starters"] == []
        assert out["rev"]["state"] == expected

    def test_the_metric_list_is_read_once_for_the_whole_render(self, reach):
        """Several agents can need the fallback on one page. The list is the
        same for all of them, and a read per agent is the N+1 this resolver
        has already had removed from it once."""
        agents = [{"id": f"ag{i}", "slug": f"a{i}", "name": f"A{i}", "knowledge": json.dumps(["p1"])} for i in range(4)]
        out = reach(
            agents,
            [{**PKG, "id": "p1", "name": "Revenue Core", "example_questions": []}],
            accessible={"p1"},
            status={"p1": "ready"},
            metrics=[MRR],
            tools=frozenset({"query", "glossary_search"}),
            member_tables={"p1": ["subscriptions"]},
        )
        assert all(out[f"a{i}"]["starters"] for i in range(4))
        assert reach.metric_reads == 1, f"read the metric list {reach.metric_reads}x for one render"


class TestTheResolveCapDoesNotDecideWhatWasAuthored:
    def test_a_question_past_the_old_cap_is_still_found(self, reach):
        """The reported case: 25 packages, the only authored question on the
        25th. At a cap of 24 the agent said "nobody wrote one" while the plain
        chat offered that very question — one page, two answers."""
        ids = [f"p{i}" for i in range(1, 26)]
        packages = [
            {
                **PKG,
                "id": i,
                "name": f"Bucket {i}",
                "example_questions": ["The question on the last one"] if i == "p25" else [],
            }
            for i in ids
        ]
        out = reach(
            [{"id": "ag1", "slug": "scale", "name": "Scale", "knowledge": json.dumps(ids)}],
            packages,
            accessible=set(ids),
            status={i: "ready" for i in ids},
        )
        assert [s["text"] for s in out["scale"]["starters"]] == ["The question on the last one"]
        assert out["scale"]["state"] == "ready"

    def test_the_cap_is_high_enough_to_be_a_backstop_not_a_policy(self):
        assert web_router.CHAT_AGENT_RESOLVE_CAP >= 200


class TestTheMetricFallbackRespectsReadinessToo:
    """RBAC says who may ask; it does not say whether the answer can be got.

    A table stays perfectly accessible after its source loses its credential.
    The authored-question path already withheld that package's questions for
    exactly that reason — and the metric fallback beneath it then offered a
    question over the same table, because it gated on grants alone. One
    package, two answers, and the second one is the confident-but-unanswerable
    question this whole page exists to stop shipping.
    """

    def test_a_metric_over_a_dead_source_is_not_offered(self, plain):
        out = plain(
            [{**PKG, "example_questions": []}],
            [MRR],
            all_tables=("subscriptions",),
            unreadable=("subscriptions",),
        )
        assert out["starters"] == []

    def test_the_same_metric_is_offered_once_the_source_can_be_read(self, plain):
        """The control. Same metric, same table, credential present."""
        out = plain([{**PKG, "example_questions": []}], [MRR], all_tables=("subscriptions",))
        assert [s["source"]["kind"] for s in out["starters"]] == ["metric_value"] * len(out["starters"])
        assert out["starters"]

    def test_a_metric_over_a_table_pinned_to_nothing_is_still_offered(self, plain):
        """A table with no connection has nothing to authenticate against —
        local parquet is the ordinary case, and must not read as broken."""
        out = plain(
            [{**PKG, "example_questions": []}],
            [MRR],
            all_tables=("subscriptions",),
            unreadable=(),
        )
        assert out["starters"]


class TestScopeResolutionIsBulk:
    """An agent's scope items carry no kind, so resolving one meant probing all
    three registries until something answered — three reads per item, per
    agent, per render. Raising the resolution cap made that arithmetic much
    worse, which is what review flagged.

    Indexed once per render instead. The per-id probe stays as the fallback for
    an id the (capped) index missed, so an instance past the cap still cannot
    report an agent's data as deleted.
    """

    def test_many_items_across_many_agents_do_not_probe_per_item(self, reach):
        ids = [f"p{i}" for i in range(1, 21)]
        packages = [{**PKG, "id": i, "name": f"Bucket {i}", "example_questions": []} for i in ids]
        agents = [{"id": f"ag{n}", "slug": f"a{n}", "name": f"A{n}", "knowledge": json.dumps(ids)} for n in range(3)]
        reach(agents, packages, accessible=set(ids), status={i: "ready" for i in ids})
        assert reach.package_gets == 0, (
            f"resolved by probing {reach.package_gets} time(s); the index should have answered"
        )

    def test_an_id_the_index_missed_still_resolves(self, reach, monkeypatch):
        """The safety net. A capped `list` that omits a row must not turn into
        "the data this agent was given is no longer available"."""
        out = reach(
            [{"id": "ag1", "slug": "a1", "name": "A1", "knowledge": json.dumps(["p_hidden"])}],
            [{**PKG, "id": "p_hidden", "name": "Hidden", "example_questions": ["q?"]}],
            accessible={"p_hidden"},
            status={"p_hidden": "ready"},
            hide_from_list=("p_hidden",),
        )
        assert out["a1"]["state"] != "scope_gone", "a capped list read as a deletion"
        assert [i["name"] for i in out["a1"]["reach"]] == ["Hidden"]


class TestADelegatedGrantOutlivesItsGranterOnlyIfTheyStillHaveIt:
    """The other half of `_resolve_selected`, which this page used to skip.

    Only a distinct ADMIN's grant is unconditioned. Every other granter's row
    survives while the item is in that identity's own reach — so a colleague
    who granted a package and later lost it takes the row down with them. The
    landing accepted any distinct granter, which left it offering questions the
    turn refuses: the one thing this feature promises not to do.
    """

    def _row(self, **over):
        row = _agent(knowledge="[]", owner_user_id="u1")
        row.update(over)
        return row

    def _run(self, reach, *, granter_has):
        return reach(
            [self._row()],
            [PKG],
            status={"p1": "ready"},
            grants={"data_package": frozenset()},  # the owner reaches nothing
            admins=(),  # …and the granter is not an admin
            granter_reach={"colleague-7": frozenset({"p1"}) if granter_has else frozenset()},
            scope={"a1": [{"item_type": "data_package", "item_id": "p1", "granted_by": "colleague-7"}]},
        )

    def test_a_granter_who_still_has_it_keeps_the_row_alive(self, reach):
        block = self._run(reach, granter_has=True)["revenue"]
        assert block["reach"][0]["status"] == "ready"
        assert block["starters"], "a package the runtime accepts lost its questions"

    def test_a_granter_who_lost_it_takes_the_row_with_them(self, reach):
        """The reviewed case: the grant was real when written and is not any more."""
        block = self._run(reach, granter_has=False)["revenue"]
        assert block["reach"][0]["status"] != "ready"
        assert block["starters"] == [], "offered a question the turn would refuse"


class TestAGrantIsNotQueryAccess:
    """Under classic stack membership an "available" grant confers nothing
    until the reader subscribes.

    The gate read raw data-package grants, so it admitted a package whose
    tables were still outside the caller's effective stack — and published its
    authored questions to somebody whose query would be refused. The grant is
    real; the answer is not available yet.
    """

    def test_a_granted_but_unsubscribed_package_does_not_publish_its_questions(self, plain):
        out = plain(
            [{**PKG, "example_questions": ["Which accounts churned after the price change?"]}],
            [],
            queryable=frozenset(),  # granted, but not in the stack
            members={"p1": ["subscriptions"]},
        )
        assert out["starters"] == []
        assert "churned after the price change" not in json.dumps(out)

    def test_the_same_package_publishes_once_it_is_in_the_stack(self, plain):
        """The control — nothing about the grant changed, only the stack."""
        out = plain(
            [{**PKG, "example_questions": ["Which accounts churned after the price change?"]}],
            [],
            queryable=frozenset({"subscriptions"}),
            members={"p1": ["subscriptions"]},
        )
        assert [s["text"] for s in out["starters"]] == ["Which accounts churned after the price change?"]

    def test_god_mode_is_unaffected(self, plain):
        """`None` from the stack resolver means no gating at all, and an admin
        must not lose questions to a rule about subscriptions."""
        out = plain(
            [{**PKG, "example_questions": ["Which accounts churned after the price change?"]}],
            [],
            queryable=None,
            members={"p1": ["subscriptions"]},
        )
        assert out["starters"]
