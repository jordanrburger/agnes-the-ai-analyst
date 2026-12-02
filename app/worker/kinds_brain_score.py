from __future__ import annotations

from app.worker.registry import ClaimContext

KIND = "brain-score-run"


def _chat_runtime():
    from app.chat.manager import get_current_chat_loop, get_current_chat_manager

    return get_current_chat_manager(), get_current_chat_loop()


def run_brain_score_job(payload: dict, claim: ClaimContext) -> dict:
    manager, loop = _chat_runtime()
    if manager is None or loop is None:
        return {"status": "skipped", "reason": "no chat runtime in this process"}
    from app.chat.scoring_executor import ScoringExecutor
    from src.brain_score.diagnosis import LlmDiagnoser
    from src.brain_score.grading.judge import LlmJudge
    from src.brain_score.runner import run_brain_score

    return run_brain_score(
        str(payload["run_id"]),
        executor=ScoringExecutor(manager, loop),
        judge=LlmJudge(),
        diagnoser=LlmDiagnoser(),
        job_id=claim.job_id,
    )
