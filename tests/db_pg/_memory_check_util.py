from __future__ import annotations

import threading
from types import SimpleNamespace

from tests.db_pg._memory_delivery_util import MemoryWorld, memory_world

RUNNER = "memory-check-runner@system.local"
CONFIG = {
    "enabled": True,
    "approval_policy": "review",
    "min_distinct_users": 2,
    "check_runs_per_arm": 2,
    "check_margin": 0.5,
    "check_daily_budget_usd": 5.0,
}
DRAFT = {
    "title": "Bench",
    "question": "How many consultants are on bench this month?",
    "must_state": "Bench is counted with the is_bench flag.",
    "must_not_contain": ["zero billable hours"],
    "tables": ["staffing.assignments"],
    "metrics": ["made/up_metric"],
}


class RecordedTurnExecutor:
    def __init__(
        self,
        *,
        marker: str,
        right: str,
        wrong: str,
        errors: dict | None = None,
        cost: float = 0.01,
        prefix: str = "s",
        on_call=None,
        chat_capped: bool = False,
    ):
        self.marker, self.right, self.wrong = marker, right, wrong
        self.chat_capped = chat_capped
        self.errors = errors or {}
        self.cost = cost
        self.prefix = prefix
        self.on_call = on_call
        self.calls = 0
        self.sessions: list[str] = []
        self._lock = threading.Lock()

    def chat_cap_reached(self):
        return self.chat_capped

    def run(self, *, question, on_session_created, timeout_s):
        from app.chat.check_executor import TurnOutcome
        from app.chat.memory_rules import render_check_session_rules

        with self._lock:
            self.calls += 1
            call = self.calls
            session_id = f"{self.prefix}{call}"
            self.sessions.append(session_id)
        on_session_created(session_id)
        if call in self.errors:
            if self.on_call:
                self.on_call(call, session_id)
            return TurnOutcome(session_id, "", [], False, self.errors[call], 0.0)
        session = SimpleNamespace(id=session_id, user_email=RUNNER, agent_id=None, is_co_session=False, started_at=None)
        rules = "\n".join((render_check_session_rules(session) or {}).values())
        answer = self.answer_for(rules)
        if self.on_call:
            self.on_call(call, session_id)
        return TurnOutcome(session_id, answer, [{"parts": [{"type": "text", "text": answer}]}], False, None, self.cost)

    def answer_for(self, rules: str) -> str:
        return self.right if self.marker in rules else self.wrong


class DraftingExtractor:
    def __init__(self, checks=None, *, states_claim_when="is_bench"):
        self.checks = [DRAFT] if checks is None else checks
        self.states_claim_when = states_claim_when
        self.calls = 0
        self.judged = 0
        self.labels: list[tuple[str, str, str | None]] = []
        self.sessions: list[tuple[str, str, str | None]] = []
        self._lock = threading.Lock()

    def extract_json(self, **kwargs):
        from src.observability import current_llm_context

        ctx = current_llm_context()
        with self._lock:
            self.labels.append((ctx.workload, ctx.purpose, ctx.subject_id))
            self.sessions.append((ctx.workload, ctx.purpose, ctx.session_id))
            if kwargs.get("schema_name") == "memory_check_grade":
                self.judged += 1
                head, answer = kwargs["prompt"].split("\nANSWER:\n", 1)
                claim = head.split("EXPECTED CLAIM:\n", 1)[1]
                drafted = {DRAFT["must_state"], *(c.get("must_state") for c in self.checks)}
                states = self.states_claim_when in answer if claim in drafted else claim.casefold() in answer.casefold()
                return {"states_claim": states, "reason": "recorded"}
            self.calls += 1
        return {"checks": [dict(c) for c in self.checks]}


def grant_everyone(domain_id: str) -> None:
    from src.grant_scopes import EVERYONE, carrier_group_id
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(carrier_group_id(), "memory_domain", domain_id, assigned_by="admin1", scope=EVERYONE)


def use_check_config(world: MemoryWorld, monkeypatch, **overrides) -> dict:
    from src.corporate_memory import check_runner, delivery, review

    world.config = {**CONFIG, **overrides}
    for module in (check_runner, delivery, review):
        monkeypatch.setattr(module, "get_memory_config", lambda: world.config)
    return world.config


def check_world(pg_engine, monkeypatch, tmp_path) -> MemoryWorld:
    from app.auth.system_users import ensure_memory_check_runner_user

    world = memory_world(pg_engine, monkeypatch, tmp_path)
    ensure_memory_check_runner_user()
    use_check_config(world, monkeypatch)
    return world
