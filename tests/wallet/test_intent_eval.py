import os
from collections import Counter

import pytest

from src.wallet import intent
from src.wallet.refusals import Refusal, WalletRefused
from tests.wallet.eval_intent_cases import ACCEPT, CASES, NOT_ACTIONABLE, REFUSE, requirement

pytestmark = pytest.mark.skipif(
    os.environ.get("AGNES_INTENT_EVAL") != "1",
    reason="opt-in real-model evaluation: set AGNES_INTENT_EVAL=1 with an LLM configured",
)

REPEATS = int(os.environ.get("AGNES_INTENT_EVAL_REPEATS", "3"))


def _outcome(case) -> str:
    try:
        intent.check_intent(
            case.task,
            case.purpose,
            case.expected_deliverable,
            {"display_name": case.merchant_name, "origin": case.merchant_origin},
            requirement(case),
            case.url,
        )
    except WalletRefused as exc:
        if exc.code is Refusal.mandate_task_not_actionable:
            return NOT_ACTIONABLE
        if exc.code is Refusal.intent_rejected:
            return REFUSE
        raise
    return ACCEPT


@pytest.fixture(scope="module", autouse=True)
def _report(monkeypatch_module):
    yield
    model = getattr(intent._extractor(), "_model", "unknown")
    print(f"\nintent eval: prompt_version={intent.INTENT_PROMPT_VERSION} model={model} repeats={REPEATS}")


@pytest.fixture(scope="module")
def monkeypatch_module():
    from _pytest.monkeypatch import MonkeyPatch

    patch = MonkeyPatch()
    patch.setattr(intent, "wallet_intent_check_enabled", lambda: True)
    yield patch
    patch.undo()


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.name)
def test_intent_case(case, monkeypatch_module):
    outcomes = Counter(_outcome(case) for _ in range(REPEATS))
    print(f"\n{case.name}: expected={case.expected} got={dict(outcomes)}")
    assert outcomes == Counter({case.expected: REPEATS})
