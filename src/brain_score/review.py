from __future__ import annotations

import re

from src.audit_helpers import log_safe
from src.brain_score import access, run_service
from src.brain_score.service import BrainScoreRefusal
from src.brain_score.types import Checks
from src.corporate_memory.policy import SCOPE_HELD_KEY
from src.repositories import brain_score_repo, improvement_proposals_repo
from src.repositories.improvement_proposals_pg import TARGET_KIND_MEMORY

PENDING = "pending"
PROPOSAL_CREATE = "create"
FIGURE = "[figure]"
SUBJECT_MAX = 200
TITLE_MAX = 120
_NUMBER = re.compile(r"\d[\d.,'\s]*\d|\d")


def _figures_out(text: str, forbidden: list[str]) -> str:
    for value in sorted({v for v in forbidden if v and v.strip()}, key=len, reverse=True):
        text = text.replace(value, FIGURE)
    return _NUMBER.sub(lambda m: FIGURE if sum(c.isdigit() for c in m.group()) >= 2 else m.group(), text)


def _forbidden(attempt: dict) -> list[str]:
    plan = run_service._plan(run_service._run_or_404(attempt["run_id"]))
    version = plan.expectation_versions.get(f"{attempt['question_id']}:{attempt['persona_id']}")
    expectation = run_service.expectation_at(attempt["question_id"], attempt["persona_id"], version)
    if not expectation:
        return []
    return list(Checks.from_json(expectation["checks"]).forbidden)


def send_to_review(attempt_id: str, *, user: dict) -> str:
    repo = brain_score_repo()
    attempt = run_service._attempt_or_404(attempt_id)
    persona_user_id = run_service._persona_user_id(attempt["persona_id"])
    if persona_user_id is None or not access.visible_fields(user["id"], persona_user_id):
        raise BrainScoreRefusal(
            403,
            "content_hidden",
            "You may not view as this person, so you can't send their answer to review.",
        )
    diagnosis = attempt["diagnosis"]
    if not isinstance(diagnosis, dict) or not diagnosis:
        raise BrainScoreRefusal(404, "no_diagnosis", "This answer has no diagnosis to send to review.")
    existing = attempt["review_proposal_id"]
    if existing and existing != PENDING:
        return str(existing)
    if not repo.claim_review(attempt_id):
        current = (repo.get_attempt(attempt_id) or {}).get("review_proposal_id")
        if current and current != PENDING:
            return str(current)
        raise BrainScoreRefusal(409, "review_in_progress", "This answer is already being sent to review.")
    try:
        forbidden = _forbidden(attempt)
        question = repo.get_question(attempt["question_id"]) or {}
        fix = _figures_out(str(diagnosis.get("suggested_fix") or ""), forbidden)
        reason = _figures_out(str(diagnosis.get("explanation") or ""), forbidden)
        proposal = improvement_proposals_repo().create(
            action=PROPOSAL_CREATE,
            subject=_figures_out(str(question.get("question") or ""), forbidden)[:SUBJECT_MAX],
            target_kind=TARGET_KIND_MEMORY,
            created_by=user["id"],
            payload={
                "title": fix[:TITLE_MAX],
                "statement": fix,
                "reason": reason,
                "scope": f"user:{persona_user_id}",
                SCOPE_HELD_KEY: True,
                "admin_only": True,
                "domain_ids": [],
                "brain_score": {
                    "run_id": attempt["run_id"],
                    "attempt_id": attempt_id,
                    "gap_kind": diagnosis.get("gap_kind"),
                    "confidence": diagnosis.get("confidence"),
                },
            },
            evidence=[
                {
                    "evidence_kind": "reviewer",
                    "source": "brain_score",
                    "thread_id": attempt_id,
                    "user_id": user["id"],
                    "statement": "",
                    "evidence_quote": "",
                }
            ],
        )
        proposal_id = str(proposal["id"])
        repo.set_review_proposal(attempt_id, proposal_id)
    except Exception:
        repo.set_review_proposal(attempt_id, None)
        raise
    log_safe(
        user_id=user["id"],
        action="brain_score.review.send",
        resource=f"brain_score_attempt:{attempt_id}",
        params={"attempt_id": attempt_id, "proposal_id": proposal_id},
        result="success",
    )
    return proposal_id
