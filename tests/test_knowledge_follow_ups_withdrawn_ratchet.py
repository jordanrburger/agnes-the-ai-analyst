"""The follow-ups repo's notion of "withdrawn" is the memory API's, not a
second definition that can drift (spec 2026-09-16 §2.3, adversarial review)."""

from __future__ import annotations


def test_withdrawn_statuses_match_the_bundles():
    from app.api.memory import WITHDRAWN_STATUSES as bundle_withdrawn
    from src.repositories.knowledge_follow_ups_pg import WITHDRAWN_STATUSES as repo_withdrawn

    assert repo_withdrawn == bundle_withdrawn
