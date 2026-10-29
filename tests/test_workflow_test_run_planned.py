from types import SimpleNamespace

from src.workflows.engine import status as S
from src.workflows.engine.executors import EffectPlan
from src.workflows.engine.walk import Walk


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
        retry="never",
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
    assert planned["characters"] < planned["bytes"]
    assert planned["bytes"] > 262144
    assert planned["payload_hash"] == decision["receipt"]["payload_hash"]
    assert "payload" not in planned
