import contextlib
import time
from unittest import mock

from src.corporate_memory.briefs import BRIEF_KIND, BRIEF_SUBJECT, BriefText, shortlist
from src.corporate_memory.briefs_consolidate import parse_groups

from src.corporate_memory import briefs
from src.corporate_memory.knowledge_scope import AuthorScope
from src.corporate_memory.remark_sort import Placement
from src.corporate_memory.retrieval import Candidate


def gap(proposal_id, *, subject, kind, scope, statement="old brief"):
    return {
        "id": proposal_id,
        "target_kind": "source_gap",
        "status": "unverified",
        "subject": subject,
        "payload": {"title": subject, "statement": statement, "scope": scope, BRIEF_SUBJECT: subject, BRIEF_KIND: kind},
    }


class FakeProposals:
    def __init__(self, rows, calls=None):
        self.rows = {r["id"]: r for r in rows}
        self.calls = calls if calls is not None else []

    def open_with_payload_value(self, *, target_kind, key, value, reader):
        return [r for r in self.rows.values() if r["target_kind"] == target_kind and r["payload"].get(key) == value]

    def by_ids(self, proposal_ids, *, reader):
        return [self.rows[i] for i in proposal_ids if i in self.rows]

    def get(self, proposal_id, *, reader):
        return self.rows.get(proposal_id)

    def lock(self, proposal_id, *, conn):
        return self.rows.get(proposal_id)

    def add_evidence(self, proposal_id, evidence, *, conn=None):
        self.calls.append("add_evidence")
        return 1


class EmptyIndex:
    def rank_scored(self, query, k=20, *, admits=None):
        return [], False


class FixedIndex:
    def __init__(self, ids):
        self.ids = ids

    def rank_scored(self, query, k=20, *, admits=None):
        found = [Candidate("proposal", i, "", "", (), "all") for i in self.ids]
        return [(c, 1.0) for c in found if admits is None or admits(c)], False


class FakeItems:
    @contextlib.contextmanager
    def transaction(self):
        yield None


class FakePlacements:
    def place(self, signal_id, **kwargs):
        return True


def run_join_with_combine_results(results):
    calls = []
    proposals = FakeProposals([gap("g1", subject="budget_changes", kind="existing_table", scope="all")], calls)
    run = mock.Mock(
        proposals=proposals,
        deadline=time.monotonic() + 600,
        stats={"combined": 0, "attached": 0, "source_gaps": 0},
        reopened=set(),
        brief_index=EmptyIndex(),
    )
    run._author_scope.return_value = AuthorScope()
    outcomes = iter(results)

    def combine(*args, **kwargs):
        calls.append("combine")
        return next(outcomes)

    signal = {"id": "s1", "source": "chat", "thread_id": "t1", "statement": "budget change has no date"}
    placement = Placement("brief", "existing_table", "budget_changes", False, "r")
    with (
        mock.patch.object(briefs, "write_brief", return_value=BriefText("g1", "Budget changes", "new brief")),
        mock.patch.object(briefs, "_combine_brief", side_effect=combine),
        mock.patch.object(briefs, "memory_signal_placements_repo", return_value=FakePlacements()),
        mock.patch.object(briefs, "memory_items_repo", return_value=FakeItems()),
    ):
        briefs.join_brief(run, signal, placement)
    return calls


def test_a_team_remark_never_shortlists_an_org_wide_brief():
    repo = FakeProposals([gap("g1", subject="budget_changes", kind="existing_table", scope="all")])
    assert (
        shortlist(
            "budget change dates",
            kind="existing_table",
            scope="group:sales",
            subject="budget_changes",
            index=EmptyIndex(),
            repo=repo,
        )
        == []
    )


def test_a_nearer_brief_about_another_subject_is_never_shortlisted():
    repo = FakeProposals(
        [
            gap("g1", subject="budget_changes", kind="existing_table", scope="all"),
            gap("g2", subject="plan_activities", kind="existing_table", scope="all"),
            gap("g3", subject="Budget Changes", kind="new_table", scope="all"),
        ]
    )
    index = FixedIndex(["g2", "g3", "g1"])
    assert [
        c["id"]
        for c in shortlist("x", kind="existing_table", scope="all", subject="budget_changes", index=index, repo=repo)
    ] == ["g1", "g3"]


def test_consolidation_never_joins_two_listed_tables_or_two_kinds_of_subject():
    briefs = [
        gap("g1", subject="opportunity", kind="existing_table", scope="all"),
        gap("g2", subject="account", kind="existing_table", scope="all"),
        gap("g3", subject="knowledge-base.md", kind="document", scope="all"),
        gap("g4", subject="Opportunity close dates", kind="existing_table", scope="all"),
    ]
    reply = {
        "groups": [
            {"ids": [1, 2], "kind": "existing_table", "subject": "crm"},
            {"ids": [3, 4], "kind": "document", "subject": "knowledge base"},
            {"ids": [4, 1], "kind": "existing_table", "subject": "opportunities"},
        ]
    }
    groups = parse_groups(reply, briefs, {"opportunity", "account"})
    assert [(g.ids, g.kind, g.subject) for g in groups] == [(("g4", "g1"), "existing_table", "opportunity")]


def test_a_lost_rewrite_race_retries_once_then_keeps_the_evidence():
    calls = run_join_with_combine_results([False, False])
    assert calls == ["combine", "combine", "add_evidence"]
