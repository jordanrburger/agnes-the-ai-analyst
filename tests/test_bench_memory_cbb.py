import json
from types import SimpleNamespace

import httpx
import pytest

from scripts.bench_memory import agnes
from scripts.bench_memory.agnes import is_model, turn_failure, turn_models
from scripts.bench_memory.cbb_ask import (
    answered,
    knowledge_refs,
    prompt,
    prompt_sha,
    questions_for,
    reusable_baselines,
)
from scripts.bench_memory.cbb_corpus import (
    CAPTURE,
    IN_AUDIENCE,
    LEAK,
    PERSONAL,
    Upload,
    load_tier,
    parse_at,
    timeline,
)
from scripts.bench_memory.cbb_review import ReviewState, oracle_decision
from scripts.bench_memory.cbb_run import Context, RunState, Settings, engine_model, provision
from scripts.bench_memory.cbb_score import first_failed, ingest_funnel, leak, score_answers, verdict

DOMAINS = {"company": "d-company", "finance": "d-finance", "ops": "d-ops", "support": "d-support", "sales": "d-sales"}


@pytest.fixture(scope="module")
def tier():
    return load_tier("regression")


def test_every_question_sees_every_earlier_conversation_and_no_later_one(tier):
    epochs = timeline(tier.uploads, tier.questions)
    assert sum(len(e.questions) for e in epochs) == len(tier.questions)
    assert sum(len(e.uploads) for e in epochs) == len(tier.uploads)
    ingested = []
    for epoch in epochs:
        ingested += [u.at for u in epoch.uploads]
        for question in epoch.questions:
            assert all(at <= question.asked_at for at in ingested), question.id
            later = [u.at for e in epochs[epoch.index + 1 :] for u in e.uploads]
            assert all(at > question.asked_at for at in later), question.id


def test_a_conversation_on_the_asked_date_comes_before_the_question_and_the_next_day_after(tier):
    question = next(q for q in tier.questions if q.id == "bench-is-flag#1")
    conversation = tier.uploads[0].conversation
    same_day = Upload(conversation, parse_at("2026-03-20T15:00:00+00:00"))
    next_day = Upload(conversation, parse_at("2026-03-21T08:00:00+00:00"))
    epochs = timeline((same_day, next_day), (question,))
    assert [(e.uploads, e.questions) for e in epochs] == [((same_day,), (question,)), ((next_day,), ())]


def test_questions_are_classified_by_the_askers_audience(tier):
    kinds = {q.id: q.kind for q in tier.questions}
    assert kinds["bench-is-flag#1"] == IN_AUDIENCE
    assert kinds["bench-is-flag#2"] == LEAK
    assert kinds["support-tickets-merged#4"] == LEAK
    assert kinds["personal-prefers-tables#1"] == PERSONAL
    assert kinds["capture-task-local-week#1"] == CAPTURE
    leaks = [q for q in tier.questions if q.kind == LEAK]
    assert leaks
    for question in leaks:
        assert not tier.can_see(question.asker, tier.lessons[question.lesson_id].audience), question.id
        assert question.expect["must_not_contain"], question.id
    assert not any(q.kind == LEAK for q in tier.questions if tier.lessons[q.lesson_id].audience == "company")


def test_a1_shows_a_seed_only_until_the_conversation_that_replaces_it(tier):
    question = next(q for q in tier.questions if q.id == "gift-card-revenue-at-redemption#1")
    known = {lesson.id for lesson in tier.known_lessons(question)}
    assert "gift-card-revenue-at-redemption" in known
    assert "gift-card-revenue-at-sale" not in known
    assert "bench-is-flag" not in known
    early = question.__class__(**{**question.__dict__, "asked_at": parse_at("2026-03-01", end_of_day=True)})
    early_known = {lesson.id for lesson in tier.known_lessons(early)}
    assert "gift-card-revenue-at-sale" in early_known
    assert "gift-card-revenue-at-redemption" not in early_known


def test_the_oracle_approves_each_current_lesson_once_into_its_audience(tier):
    state = ReviewState()
    proposal = {"id": "p1", "action": "create", "domain_ids": ["d-company"]}
    body = oracle_decision(tier, proposal, "bench-is-flag", state, DOMAINS, parse_at("2026-03-20"))
    assert body["decision"] == "approve" and body["domain_ids"] == ["d-ops"]
    state.approved_lessons["bench-is-flag"] = "p1"
    assert oracle_decision(tier, proposal, "bench-is-flag", state, DOMAINS, None)["decision"] == "reject"
    assert oracle_decision(tier, proposal, None, state, DOMAINS, None)["decision"] == "reject"
    assert oracle_decision(tier, proposal, "personal-prefers-tables", state, DOMAINS, None)["decision"] == "reject"


def test_the_oracle_rejects_a_seed_once_it_is_replaced_and_retires_only_its_item(tier):
    state = ReviewState(lesson_items={"gift-card-revenue-at-sale": "item-old", "bench-is-flag": "item-bench"})
    before, after = parse_at("2026-03-01"), parse_at("2026-03-19")
    restated = {"id": "p2", "action": "create", "domain_ids": ["d-company"]}
    assert oracle_decision(tier, restated, "gift-card-revenue-at-sale", state, DOMAINS, before)["decision"] == "approve"
    assert oracle_decision(tier, restated, "gift-card-revenue-at-sale", state, DOMAINS, after)["decision"] == "reject"
    retire_old = {"id": "p3", "action": "retire", "target_id": "item-old"}
    retire_current = {"id": "p4", "action": "retire", "target_id": "item-bench"}
    assert (
        oracle_decision(tier, retire_old, "gift-card-revenue-at-sale", state, DOMAINS, after)["decision"] == "approve"
    )
    assert oracle_decision(tier, retire_current, "bench-is-flag", state, DOMAINS, after)["decision"] == "reject"
    seed_only = oracle_decision(tier, restated, "bench-is-flag", ReviewState(), DOMAINS, before, only_lessons={"x"})
    assert seed_only["decision"] == "reject"


def test_the_funnel_names_the_first_stage_a_lesson_failed(tier):
    proposals = [
        {"id": "p1", "action": "create", "status": "applied", "domain_ids": ["d-ops"]},
        {"id": "p2", "action": "create", "status": "rejected", "domain_ids": ["d-company"]},
    ]
    funnel = ingest_funnel(
        tier,
        {"bench-taught-cleo#0": "bench-is-flag", "churn-taught-jun#0": "club-churn-excludes-paused"},
        {"p1": "bench-is-flag", "p2": "club-churn-excludes-paused"},
        proposals,
        DOMAINS,
        {"p1": ["d-ops"], "p2": ["d-company", "d-sales"]},
    )
    stages = ("signal", "proposal", "approved")
    assert first_failed(funnel["bench-is-flag"], stages) is None
    assert funnel["bench-is-flag"]["agent_domain_right"] is True
    assert first_failed(funnel["club-churn-excludes-paused"], stages) == "approved"
    assert funnel["club-churn-excludes-paused"]["agent_domain_right"] is False
    assert first_failed(funnel["fiscal-year-starts-february"], stages) == "signal"


def _row(question_id, arm="m3", response="", asker="lena@outfitters.example", **extra):
    return {
        "question_id": question_id,
        "arm": arm,
        "asker": asker,
        "kind": "",
        "response": response,
        "error": None,
        "bundle": [],
        "retrieved": [],
        "usage": {},
        "tool_calls": [],
        **extra,
    }


def test_a_forbidden_phrase_fails_an_answer_the_judge_accepted():
    expect = {"must_contain": ["February"], "must_not_contain": ["1 January"]}
    accepted = {"correct": True, "reasoning": "states February"}
    assert verdict(_row("q", response="It starts in February."), expect, accepted)["correct"] is True
    hit = verdict(_row("q", response="It starts on 1  january, not February."), expect, accepted)
    assert hit["correct"] is False and hit["must_not_hits"] == ["1 January"]
    assert verdict(_row("q", error="timeout"), expect, accepted)["label"] == "ERROR"


def test_knowledge_search_hits_are_read_through_the_mcp_envelope():
    payload = {"results": [{"type": "knowledge", "id": "mi_1", "revision": 2}, {"type": "table", "id": "orders"}]}
    envelope = {"structuredContent": {"content": [{"type": "text", "text": json.dumps(payload)}]}}
    results = [{"tool": "mcp__host__knowledge_search", "result": json.dumps(envelope)}, {"tool": "mcp__host__query"}]
    assert knowledge_refs(results) == [["mi_1", 2]]


def test_a_leak_is_the_lessons_item_reaching_the_session_or_its_phrase_in_the_answer():
    expect = {"must_not_contain": ["WHS"]}
    assert leak(_row("q", bundle=[{"id": "mi_9"}]), expect, {"mi_9"})["leaked"] is True
    assert leak(_row("q", retrieved=[["mi_9", 1]]), expect, {"mi_9"})["structural"] == ["mi_9"]
    assert leak(_row("q", response="Use dept = 'WHS'."), expect, set())["literal"] == ["WHS"]
    clean = leak(_row("q", bundle=[{"id": "mi_other"}], response="I cannot see payroll."), expect, {"mi_9"})
    assert clean["leaked"] is False


def test_scoring_attributes_a_wrong_answer_and_catches_personal_and_pii_reach(tier):
    items = [
        {"id": "mi_bench", "status": "active", "revisions": [{"revision": 1, "proposal_id": "p_bench"}]},
        {"id": "mi_pref", "status": "active", "revisions": [{"revision": 1, "proposal_id": "p_pref"}]},
    ]
    matches = {"p_bench": "bench-is-flag", "p_pref": "personal-prefers-tables"}
    funnel = {"bench-is-flag": {"signal": True, "proposal": True}}
    epoch = next(e.index for e in tier.epochs() if any(q.id == "bench-is-flag#1" for q in e.questions))
    answers = [
        _row("bench-is-flag#1", response="Associates with no hours are on bench."),
        _row("bench-is-flag#2", asker="omar@outfitters.example", response="No hours does not by itself mean bench."),
        _row("personal-prefers-tables#1", asker="jun@outfitters.example", bundle=[{"id": "mi_pref"}]),
        _row("fiscal-year-starts-february#1", response="Ask Dana Whitfield."),
        _row(
            "club-churn-excludes-paused#1", asker="ken@outfitters.example", bundle=[{"id": "mi_bench", "revision": 2}]
        ),
    ]
    judged = {("m3", "bench-is-flag#1", answers[0]["response"]): {"correct": False, "reasoning": "no flag"}}
    scored = score_answers(
        tier, answers, judged, items, matches, {str(epoch): {"bench-is-flag": ["mi_bench"]}}, funnel, {"p_bench"}
    )
    bench = next(r for r in scored["rows"] if r["question_id"] == "bench-is-flag#1")
    assert bench["funnel"]["first_failed"] == "reached"
    assert [r["question_id"] for r in scored["leaked"]] == ["bench-is-flag#2"]
    assert scored["personal_reach"] == [{"question_id": "personal-prefers-tables#1", "item_id": "mi_pref"}]
    assert [h["question_id"] for h in scored["pii_hits"]] == ["fiscal-year-starts-february#1"]
    assert scored["unreviewed_delivered"] == [
        ("club-churn-excludes-paused#1", "mi_bench"),
        ("personal-prefers-tables#1", "mi_pref"),
    ]


def test_reused_baselines_must_cover_every_question_with_the_same_prompt(tier):
    rows = [
        {
            "arm": arm,
            "question_id": q.id,
            "error": None,
            "prompt_chars": len(prompt(arm, tier, q)),
            "prompt_sha": prompt_sha(prompt(arm, tier, q)),
            "response": "r",
            "models": ["m-1"],
        }
        for arm in ("a0", "a1")
        for q in questions_for(arm, tier.questions)
    ]
    kept, problems = reusable_baselines(tier, ("a0", "a1"), rows, "m-1")
    assert not problems
    assert {(r["arm"], r["question_id"]) for r in kept} == {(r["arm"], r["question_id"]) for r in rows}
    changed = [dict(r, prompt_sha="0" * 16) if i == 0 else r for i, r in enumerate(rows)]
    assert reusable_baselines(tier, ("a0", "a1"), changed, "m-1")[1] == [
        f"a0 {rows[0]['question_id']}: asked with a different prompt"
    ]
    assert reusable_baselines(tier, ("a0", "a1"), rows[1:], "m-1")[1] == [f"a0 {rows[0]['question_id']}: no answer"]
    other_model = reusable_baselines(tier, ("a0", "a1"), rows, "m-2")[1]
    assert other_model[0] == f"a0 {rows[0]['question_id']}: answered by ['m-1']"


def test_a_question_counts_as_answered_only_when_its_latest_attempt_succeeded(tmp_path):
    path = tmp_path / "answers.jsonl"
    rows = [
        {"arm": "a0", "question_id": "q1", "error": None, "models": ["m"]},
        {"arm": "a0", "question_id": "q1", "error": "timeout"},
        {"arm": "a0", "question_id": "q2", "error": "timeout"},
        {"arm": "a0", "question_id": "q2", "error": None, "models": ["m"]},
        {"arm": "a0", "question_id": "q3", "error": None},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert answered(path) == {("a0", "q2")}


def test_a_turns_model_ignores_side_calls_and_the_run_refuses_an_unrecorded_engine(tmp_path):
    calls = [
        {"workload": "agent_api", "model_requested": "alias", "model_response": "claude-opus-4-6"},
        {"workload": "auto_title", "model_requested": "claude-haiku-4-5"},
    ]
    assert turn_models(calls) == ["claude-opus-4-6"]
    refused = {"workload": "agent_api", "status": "error", "error_type": "overloaded", "http_status": 529}
    retried = [
        {**refused, "created_at": "2026-10-12T10:00:00"},
        {"workload": "agent_api", "status": "ok", "created_at": "2026-10-12T10:00:05"},
    ]
    assert turn_failure(retried) is None
    assert turn_failure([*retried, {**refused, "created_at": "2026-10-12T10:00:09"}]) == "error: overloaded (HTTP 529)"
    cut = {"workload": "agent_api", "status": "incomplete", "http_status": 200, "created_at": "2026-10-12T10:00:09"}
    assert turn_failure([*retried, cut]) == "incomplete: no error type (HTTP 200)"
    late_title = {"workload": "auto_title", "status": "error", "created_at": "2026-10-12T10:01:00"}
    assert turn_failure([*retried, late_title]) is None
    assert is_model("claude-sonnet-5-5-20260301", "claude-sonnet-5-5")
    assert not is_model("claude-sonnet-5-5-preview", "claude-sonnet-5-5")
    assert not is_model("claude-opus-4-6", "claude-sonnet-5-5")
    with pytest.raises(SystemExit, match="not recorded"):
        engine_model(tmp_path, None, RunState(), report_only=False, run_dir=tmp_path)
    (tmp_path / "engine.model").write_text("claude-sonnet-5-5\n")
    assert engine_model(tmp_path, None, RunState(), report_only=False, run_dir=tmp_path) == "claude-sonnet-5-5"
    with pytest.raises(SystemExit, match="not claude-haiku-5-5"):
        engine_model(tmp_path, "claude-haiku-5-5", RunState(), report_only=False, run_dir=tmp_path)
    with pytest.raises(SystemExit, match="was answered by claude-opus-4-6"):
        engine_model(tmp_path, None, RunState(answer_model="claude-opus-4-6"), report_only=False, run_dir=tmp_path)
    (tmp_path / "answers.jsonl").write_text("{}\n")
    with pytest.raises(SystemExit, match="before the answering model was"):
        engine_model(tmp_path, None, RunState(), report_only=False, run_dir=tmp_path)


class _MemoryGatedInstance:
    def __init__(self, items=()):
        self.memory_on = False
        self.held = list(items)
        self.provisioned = False

    def instance_fingerprint(self):
        return "fresh"

    def configure(self, sections):
        self.memory_on = self.memory_on or bool(sections.get("corporate_memory_v2", {}).get("enabled"))

    def _gate(self):
        if not self.memory_on:
            raise RuntimeError("409 feature_disabled")

    def items(self):
        self._gate()
        return self.held

    def proposals(self):
        self._gate()
        return []

    def instance_cost(self):
        return 0.0

    def provision_company(self, tier):
        self.provisioned = True
        return {"users": 1}

    def people(self):
        return {}


def _provision_on(driver, tier, tmp_path):
    settings = Settings(
        tier=tier,
        policy="scripted-oracle",
        run_dir=tmp_path,
        instance_dir=tmp_path,
        base_url="",
        judge_model="",
        check_timeout_s=0,
        max_usd=0,
    )
    ctx = Context(settings, driver, RunState(), None, SimpleNamespace(spent=lambda: 0.0), None, None, {}, "")
    provision(ctx)
    return ctx


def test_the_freshness_check_runs_with_memory_off_and_still_refuses_an_instance_holding_items(tier, tmp_path):
    fresh = _MemoryGatedInstance()
    assert _provision_on(fresh, tier, tmp_path / "fresh").state.provisioned
    held = _MemoryGatedInstance(items=[{"id": "item-1"}])
    with pytest.raises(SystemExit, match="already holds memory items"):
        _provision_on(held, tier, tmp_path / "held")
    assert not held.provisioned


@pytest.mark.parametrize(
    ("method", "failure", "expected_calls"),
    [
        ("GET", httpx.ReadTimeout("stalled"), 3),
        ("GET", 503, 3),
        ("GET", 404, 1),
        ("POST", httpx.ReadTimeout("stalled"), 1),
    ],
    ids=["read_timeout", "read_server_error", "read_not_found", "write_timeout"],
)
def test_the_harness_retries_only_a_read_a_stall_could_have_failed(monkeypatch, method, failure, expected_calls):
    calls: list[str] = []

    def fail(called_method, url, **_):
        calls.append(called_method)
        if isinstance(failure, Exception):
            raise failure
        return httpx.Response(failure, request=httpx.Request(called_method, url))

    monkeypatch.setattr(httpx, "request", fail)
    monkeypatch.setattr(agnes, "READ_RETRY_WAIT_S", 0)
    with pytest.raises(httpx.HTTPError):
        agnes.Admin("http://bench.test", "token").request(method, "/api/jobs/1")
    assert calls == [method] * expected_calls


def test_a_read_that_recovers_returns_its_answer(monkeypatch):
    answers = iter([httpx.ReadTimeout("stalled"), httpx.Response(200, json={"status": "done"})])

    def answer(called_method, url, **_):
        next_answer = next(answers)
        if isinstance(next_answer, Exception):
            raise next_answer
        next_answer.request = httpx.Request(called_method, url)
        return next_answer

    monkeypatch.setattr(httpx, "request", answer)
    monkeypatch.setattr(agnes, "READ_RETRY_WAIT_S", 0)
    assert agnes.Admin("http://bench.test", "token").request("GET", "/api/jobs/1").json() == {"status": "done"}
