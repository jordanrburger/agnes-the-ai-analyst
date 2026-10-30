import json
from types import SimpleNamespace

from src.workflows import contracts as contract_registry

from src.workflows.engine import status as S
from src.workflows.engine.executors import EffectPlan
from src.workflows.engine.walk import Ctx, Walk


class _Repo:
    def __init__(self):
        self.finished = []

    def finish_step(self, root_id, step_id, state, decision, output, fence=None):
        self.finished.append((state, decision, output))
        return True


class _Executor:
    def simulate(self, sctx, plan):
        return {"message_id": "sim-1"}


def _walk():
    repo = _Repo()
    co = SimpleNamespace(engine=repo, fence=None)
    info = SimpleNamespace(run={"root_run_id": "r1", "mode": "test"})
    return Walk(co=co, info=info), repo


def _plan(text):
    return EffectPlan(
        contract_name="slack.post_message",
        effect="write",
        retry="once",
        payload={"contract": "slack.post_message", "input": {"text": text}},
        destination={"channel": "C1"},
    )


def _simulate(text):
    walk, repo = _walk()
    sr = {"id": "s1", "step_path": "notify"}
    status = walk.simulate("notify", sr, SimpleNamespace(steps={}), _Executor(), None, _plan(text))
    assert status == S.DONE
    return repo.finished[0][1]


def test_a_test_run_keeps_the_planned_action_next_to_the_receipt():
    decision = _simulate("Weekly cost is up 12%")
    assert decision["planned"] == {
        "payload": {"contract": "slack.post_message", "input": {"text": "Weekly cost is up 12%"}},
        "destination": {"channel": "C1"},
    }
    assert decision["receipt"]["label"] == "simulated"


def test_a_planned_action_over_the_cap_keeps_its_size_in_bytes_and_the_full_hash():
    text = "č" * 150000
    decision = _simulate(text)
    planned = decision["planned"]
    assert planned["too_large"] is True
    envelope = {"payload": _plan(text).payload, "destination": _plan(text).destination}
    rendered = json.dumps(envelope, ensure_ascii=False, sort_keys=True)
    assert planned["bytes"] == len(rendered.encode("utf-8"))
    assert planned["characters"] == len(rendered)
    assert planned["bytes"] > planned["characters"]
    assert planned["payload_hash"] == decision["receipt"]["payload_hash"]
    assert "payload" not in planned


def _call(monkeypatch, mode):
    contract = SimpleNamespace(name="slack.post_message", effect="write", retry="once", fingerprint=lambda: "f")
    monkeypatch.setattr(contract_registry, "get_contract", lambda tool: contract)
    walk, repo = _walk()
    walk.run["mode"] = mode
    walk.run["id"] = "r1"
    walk.info.contract_fingerprints = None
    walk.co.registry = SimpleNamespace(action_executor=lambda name: _Executor())
    _Executor.plan = lambda self, sctx: _plan("hello")
    dispatched = []
    simulated = []
    real_simulate = Walk.simulate
    monkeypatch.setattr(Walk, "simulate", lambda self, *a, **k: simulated.append(1) or real_simulate(self, *a, **k))
    monkeypatch.setattr(Walk, "context", lambda self, *a, **k: None)
    monkeypatch.setattr(Walk, "dispatch", lambda self, *a, **k: dispatched.append(1) or S.DONE)
    sr = {"id": "s1", "step_path": "notify"}
    walk.do_call("notify", {"call": "slack.post_message"}, Ctx(), sr, SimpleNamespace(steps={}))
    return repo.finished, dispatched, simulated


def test_a_test_run_call_stores_the_plan_and_never_dispatches(monkeypatch):
    finished, dispatched, simulated = _call(monkeypatch, "test")
    assert dispatched == [] and simulated == [1]
    assert "planned" in finished[0][1]


def test_a_live_run_call_dispatches_and_stores_no_planned_action(monkeypatch):
    finished, dispatched, simulated = _call(monkeypatch, "live")
    assert dispatched == [1] and simulated == []
    assert finished == []
