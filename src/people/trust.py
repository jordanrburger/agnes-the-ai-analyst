from __future__ import annotations

_CHECK_BEFORE_WORDS = {
    "writes": "asks before writes",
    "outside": "asks before anything leaves Agnes",
    "deletes": "asks before deleting or spending",
    "every_step": "shows its plan before every step",
}

_RUN_REVIEW_WORDS = {
    "always": "answers reviewed",
    "background": "unattended answers reviewed",
}


def trust_words(check_before: str | None, run_review: str | None) -> str | None:
    parts = [
        words
        for words in (_CHECK_BEFORE_WORDS.get(check_before or ""), _RUN_REVIEW_WORDS.get(run_review or ""))
        if words
    ]
    return " · ".join(parts) if parts else None
