import contextlib
import time

from src.corporate_memory.backlog_regroup import regroup_backlog

from src.corporate_memory import backlog_regroup, question_join
from src.corporate_memory.briefs import BriefText
from src.corporate_memory.improvement_agent import MIN_CALL_SECONDS, _Stop
from src.corporate_memory.remark_sort import Placement
from src.corporate_memory.source_gaps import SemanticCoverage

STEP_SECONDS = 100.0
PLACEMENTS = {
    "brief": Placement("brief", "existing_table", "orders", False, "the orders table lacks a column"),
    "drop": Placement("drop", None, None, False, "a detail of one conversation"),
}


def gap(gap_id):
    return {
        "id": gap_id,
        "target_kind": "source_gap",
        "status": "unverified",
        "subject": f"title {gap_id}",
        "created_at": gap_id,
        "support_distinct_users": 1,
        "directive_findings": [],
        "payload": {"title": f"title {gap_id}", "statement": f"statement {gap_id}", "scope": "all"},
    }


def evidence(gap_id):
    signal_id = gap_id.replace("g", "s")
    return {
        "proposal_id": gap_id,
        "evidence_id": f"e-{gap_id}",
        "evidence_kind": "signal",
        "evidence_source": "chat",
        "evidence_thread_id": f"t-{signal_id}",
        "evidence_user_id": f"u-{signal_id}",
        "evidence_statement": f"remark {signal_id}",
        "id": signal_id,
        "source": "chat",
        "thread_id": f"t-{signal_id}",
        "signal_ordinal": 0,
        "conversation_end": None,
        "user_id": f"u-{signal_id}",
        "signal_kind": "source_gap",
        "subject": f"subject {signal_id}",
        "statement": f"remark {signal_id}",
        "evidence_quote": "",
        "audience_hint": None,
        "entities": [],
        "origin": "session_analysis",
        "confirmed_by_user": None,
        "approved_upstream": None,
        "agent_id": None,
    }


class FakeProposals:
    def __init__(self, rows):
        self.rows = {r["id"]: r for r in rows}
        self.evidence = {r["id"]: [evidence(r["id"])] for r in rows}

    def open_for_target_kind(self, target_kind, *, reader):
        return [r for r in self.rows.values() if r["status"] == "unverified"]

    def lock(self, proposal_id, *, conn):
        return self.rows.get(proposal_id)

    def rewrite_payload(self, proposal_id, *, payload, directive_findings, conn):
        self.rows[proposal_id]["payload"] = payload
        return True


class FakePlacements:
    def __init__(self, proposals):
        self.proposals = proposals
        self.rows = {}

    def gap_evidence(self, proposal_ids):
        return {i: list(self.proposals.evidence.get(i, [])) for i in proposal_ids}

    def placed(self, signal_ids):
        return {i: self.rows[i] for i in signal_ids if i in self.rows}

    def place(self, signal_id, *, conn=None, **values):
        if signal_id in self.rows:
            return False
        self.rows[signal_id] = {"signal_id": signal_id, **values}
        return True

    def set_proposal(self, signal_id, proposal_id, conn=None):
        self.rows[signal_id]["proposal_id"] = proposal_id

    def unplaced_questions(self, prompt_version):
        return []


class FakeItems:
    @contextlib.contextmanager
    def transaction(self):
        yield None


class FakeRun:
    def __init__(self, world):
        self.world = world
        self.deadline = time.monotonic() + 3600
        self.extractor = object()
        self.stats = {"stopped_early": False}
        self.semantic_coverage = SemanticCoverage()
        self.question_groups = None

    def _sort(self, signal):
        if self.deadline - self.world.now() < MIN_CALL_SECONDS:
            raise _Stop
        self.world.elapsed += STEP_SECONDS
        self.world.sorted_signal_ids.append(str(signal["id"]))
        return PLACEMENTS[self.world.sort_results.pop(0)]

    def handle(self, signal, handled):
        return None


class FakeWorld:
    def __init__(self, monkeypatch, *, gaps, sort_results):
        self.started = time.monotonic()
        self.elapsed = 0.0
        self.sort_results = list(sort_results)
        self.sorted_signal_ids = []
        self.proposals = FakeProposals(gaps)
        self.placements = FakePlacements(self.proposals)
        self.run = FakeRun(self)
        monkeypatch.setattr(backlog_regroup, "improvement_proposals_repo", lambda: self.proposals)
        monkeypatch.setattr(backlog_regroup, "memory_signal_placements_repo", lambda: self.placements)
        monkeypatch.setattr(backlog_regroup, "memory_items_repo", FakeItems)
        monkeypatch.setattr(backlog_regroup, "decide", self.decide)
        monkeypatch.setattr(backlog_regroup, "merge_gaps", self.merge)
        monkeypatch.setattr(backlog_regroup, "write_brief", self.write)
        monkeypatch.setattr(question_join, "open_groups", lambda: [])

    def now(self):
        return self.started + self.elapsed

    def budget_for(self, *, calls):
        return calls * STEP_SECONDS + 1.0

    def decide(self, proposal_id, *, decision, actor_id, note, policy_decision, within):
        self.proposals.rows[proposal_id]["status"] = "rejected"

    def merge(self, gap_ids, *, actor_id, mark_target):
        target, *others = gap_ids
        self.proposals.rows[target]["payload"].update(mark_target)
        for other in others:
            self.proposals.rows[other]["status"] = "merged"
            self.proposals.evidence[target] += self.proposals.evidence.pop(other)
        return target

    def write(self, extractor, *, remarks, placement, candidates, timeout_s):
        return BriefText(
            None, "orders brief", "What is wrong or missing\n- " + "; ".join(r["statement"] for r in remarks)
        )


def test_a_second_pass_after_an_interruption_sorts_nothing_twice(monkeypatch):
    world = FakeWorld(monkeypatch, gaps=[gap("g1"), gap("g2"), gap("g3")], sort_results=["brief", "drop", "brief"])
    regroup_backlog(world.run, budget_s=world.budget_for(calls=2))
    regroup_backlog(world.run, budget_s=999)
    assert world.sorted_signal_ids == ["s1", "s2", "s3"]
