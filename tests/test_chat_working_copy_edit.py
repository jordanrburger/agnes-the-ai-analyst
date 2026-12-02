from __future__ import annotations

from src.artifacts.working_copy_turns import turn_spans


def test_a_turn_with_a_foreign_revision_inside_it_is_not_clean():
    revisions = [
        {"revision": 1, "chat_session_id": "chat_1", "turn_id": "t1"},
        {"revision": 2, "chat_session_id": None, "turn_id": None},
        {"revision": 3, "chat_session_id": "chat_1", "turn_id": "t1"},
    ]

    (span,) = turn_spans(revisions)

    assert (span["before_revision"], span["after_revision"], span["clean"]) == (0, 3, False)
