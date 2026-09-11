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

        Two of the four produce questions today (a data package's authored
        `example_questions`, and the metric fallback); the other two are kinds
        an agent's reach can contain that carry no authored questions yet.
        Their entries are here so the first one wired in cannot arrive
        ungated.
        """
        for kind in ("data_package", "collection", "memory_domain", "metric"):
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
    def __init__(self, rows):
        self._rows = {r["id"]: r for r in rows}

    def get(self, pkg_id):
        return self._rows.get(pkg_id)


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
        is_admin=False,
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
        import app.api.metrics  # noqa: F401
        import src.rbac as rbac
        import src.repositories as repos

        agents = _AgentsRepo(agent_rows, scope)
        run.agents = agents
        monkeypatch.setattr(repos, "agents_repo", lambda: agents)
        monkeypatch.setattr(repos, "data_packages_repo", lambda: _Packages(packages))
        monkeypatch.setattr(repos, "memory_domains_repo", lambda: _Nothing())
        monkeypatch.setattr(repos, "file_corpora_repo", lambda: _Nothing())
        monkeypatch.setattr(rbac, "get_accessible_ids", lambda *a, **k: accessible)
        return web_router._chat_agent_reach(
            {"id": "u1"}, None, conn=None, status=status, tools=tools, is_admin=is_admin
        )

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
            assert set(block) == {"reach", "skills", "starters", "scoped", "state", "blocked", "reach_more", "skills_more"}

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
        pkgs = [
            {"id": f"p{i}", "name": f"Bucket {i:02d}", "example_questions": [f"q{i}?"]}
            for i in range(n)
        ]
        return [_agent(knowledge=json.dumps([p["id"] for p in pkgs]))], pkgs

    def test_the_line_names_a_few_and_counts_the_rest(self, reach):
        rows, pkgs = self._many(25)
        block = reach(rows, pkgs, status={p["id"]: "ready" for p in pkgs})["revenue"]
        assert len(block["reach"]) == web_router.CHAT_REACH_NAME_CAP
        assert block["reach_more"] == 25 - web_router.CHAT_REACH_NAME_CAP, (
            "the remainder is counted off the DECLARED total, so the ids past "
            "the resolution cap are included"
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
# The admin's own questions
# ---------------------------------------------------------------------------


class TestTheAdminsOwnQuestions:
    """Governance questions, and the two things that have to be true first.

    These were deleted from this page earlier on this branch, with a reason:
    no tool on the agent surface could answer "who has access to which data",
    so the one suggestion an admin was reliably offered could only be answered
    by inventing it. `admin_access_picture` landed on main while the branch was
    open and it answers exactly these three — so the deletion's premise is
    gone and the questions come back, through the same gate as every other
    starter rather than as the static client-side list they used to be.

    The gate is two-sided and both sides are load-bearing: the instance must
    register the tool, and the reader must hold EFFECTIVE admin authority (the
    tool's own routes 403 a non-admin, so offering it to one would be a
    suggestion that cannot be completed — the thing this page exists to stop).
    """

    FLOOR = frozenset({"query", "admin_access_picture"})

    def test_a_non_admin_is_never_offered_them(self):
        assert web_router._chat_admin_instance_starters(is_admin=False, tools=self.FLOOR) == []

    def test_an_instance_without_the_tool_offers_none_of_them(self):
        """Fail closed on a KNOWN floor: three confident governance questions
        whose first tool call does not exist is worse than an empty row."""
        assert web_router._chat_admin_instance_starters(is_admin=True, tools=frozenset({"query"})) == []

    def test_an_admin_on_an_instance_with_the_tool_gets_all_three(self):
        out = web_router._chat_admin_instance_starters(is_admin=True, tools=self.FLOOR)
        assert [s["text"] for s in out] == [
            "Who has access to which data?",
            "What is shared with no one?",
            "What does a non-admin see?",
        ]
        for s in out:
            assert s["requires"] == ["admin_access_picture"]
            # A short question over a long instruction. The row shows the
            # question; what gets sent tells Agnes to CHECK rather than assert.
            assert s["opener"] and s["opener"] != s["text"]
            # An instruction, not a restatement of the row. (That each one
            # tells Agnes to CHECK rather than assert is a property of the
            # copy, documented where the copy lives — asserting it by keyword
            # here would pin the words and not the property.)
            assert len(s["opener"]) > len(s["text"]) * 3
            # No "from X" under these — they came from no governed set — but
            # not a blank line either. The row sits under an agent's name and
            # its reach ("Eval Explorer / Model Evaluations"), where an
            # unlabelled "Who has access to which data?" reads as a question
            # about THAT package.
            assert s["source"]["name"] == ""
            assert s["reason"] == "about this instance"

    def test_an_unreadable_tool_floor_gates_nothing(self):
        """`None` is "could not read the registry", which concludes nothing —
        the same direction every other gate on this page takes. A landing that
        hides suggestions because an import failed has turned its own bug into
        the reader's."""
        out = web_router._chat_admin_instance_starters(is_admin=True, tools=None)
        assert len(out) == 3

    def test_they_fill_an_agents_unauthored_row(self, reach):
        out = reach(
            [_agent()],
            [{**PKG, "example_questions": []}],
            status={"p1": "ready"},
            tools=self.FLOOR,
            is_admin=True,
        )
        block = out["revenue"]
        assert [s["text"] for s in block["starters"]][0] == "Who has access to which data?"
        # The STATE still describes the data, which has no questions either
        # way. Reading `ready` off a row filled with governance questions would
        # tell the reach line that somebody authored something.
        assert block["state"] == "unauthored"

    def test_a_member_looking_at_the_same_agent_gets_an_empty_row(self, reach):
        out = reach(
            [_agent()],
            [{**PKG, "example_questions": []}],
            status={"p1": "ready"},
            tools=self.FLOOR,
        )
        assert out["revenue"]["starters"] == []
        assert out["revenue"]["state"] == "unauthored"

    def test_they_never_compete_with_a_real_data_question(self, reach):
        """An admin on a well-authored package has four questions about their
        business. A governance question in that row is the page talking about
        itself."""
        out = reach([_agent()], [PKG], status={"p1": "ready"}, tools=self.FLOOR, is_admin=True)
        block = out["revenue"]
        assert block["state"] == "ready"
        assert block["starters"]
        assert all(s["source"]["kind"] == "data_package" for s in block["starters"])

    def test_they_do_not_fill_a_broken_agents_row(self, reach):
        """`scope_gone` is not an empty waiting to be filled — the hero says
        the agent's data is gone and offers the one fix. Three governance
        questions under that sentence answer a question nobody asked."""
        out = reach(
            [_agent(knowledge=json.dumps(["ghost"]))],
            [PKG],
            status={"p1": "ready"},
            tools=self.FLOOR,
            is_admin=True,
        )
        assert out["revenue"]["state"] == "scope_gone"
        assert out["revenue"]["starters"] == []
