"""Chat-driver side of external outcomes (autonomous-coding-agents design §G).

A ``chat_message_feedback`` row with ``source='external_outcome'`` (written by
``POST /api/v1/agents/{slug}/runs/{run_id}/outcome``) is NOT a human thumb:
it feeds ``ConversationRecord.external_outcome_rating`` (latest wins per run,
pessimistic across runs), while
human rows keep feeding ``explicit_feedback_rating`` (pessimistic merge). The
late-feedback sweep applies the new rung with no LLM call.
"""

from __future__ import annotations

from app.worker.kinds_session_facets import record_from_conversation, run_session_facets
from tests.test_session_facets_worker import _CONV, _enable, _feedback_at, _stored


def _ext(verdict: str, updated_at: str, kind: str = "pr_merged", run: str = "run_a") -> dict:
    return {
        "verdict": verdict,
        "user_id": f"external:{run}:{kind}",
        "source": "external_outcome",
        "created_at": updated_at,
        "updated_at": updated_at,
    }


def test_external_rows_do_not_count_as_human_feedback():
    conv = dict(_CONV, feedback_json=[_ext("down", "2026-09-01T10:10:00+00:00", "pr_closed")])
    rec = record_from_conversation(conv)
    assert rec.explicit_feedback_rating is None
    assert rec.external_outcome_rating == -1


def test_a_row_without_a_source_is_a_human_thumb():
    """Every row written before migration 0152 has no ``source`` key in an
    older export snapshot; it is a person's thumb, as it always was."""
    conv = dict(_CONV, feedback_json=[{"verdict": "down"}])
    rec = record_from_conversation(conv)
    assert rec.explicit_feedback_rating == -1
    assert rec.external_outcome_rating is None


def test_the_latest_external_outcome_wins():
    """A PR merged and then reverted did not land; merged again after a
    reopen, it did. External outcomes are a timeline, not a vote."""
    conv = dict(
        _CONV,
        feedback_json=[
            _ext("up", "2026-09-01T10:10:00+00:00", "pr_merged"),
            _ext("down", "2026-09-02T09:00:00+00:00", "reverted"),
        ],
    )
    assert record_from_conversation(conv).external_outcome_rating == -1

    conv["feedback_json"].append(_ext("up", "2026-09-03T09:00:00+00:00", "custom"))
    assert record_from_conversation(conv).external_outcome_rating == 1


def test_human_rows_keep_the_pessimistic_merge_alongside_external_ones():
    conv = dict(
        _CONV,
        feedback_json=[
            {"verdict": "up", "source": "user"},
            {"verdict": "down", "source": "user"},
            _ext("up", "2026-09-01T10:10:00+00:00"),
        ],
    )
    rec = record_from_conversation(conv)
    assert rec.explicit_feedback_rating == -1
    assert rec.external_outcome_rating == 1


def test_the_sweep_flips_a_stored_verdict_on_an_external_outcome_without_an_llm_call(monkeypatch):
    import connectors.llm as llm_mod

    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])

    class _NoCalls:
        def extract_json(self, **_kwargs):  # pragma: no cover - asserting it is never reached
            raise AssertionError("the sweep must not make an LLM call")

    monkeypatch.setattr(llm_mod, "create_extractor_from_env_or_config", lambda *_a, **_k: _NoCalls())
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="capability_gap",
        failure_detail="Could not finish.",
        failure_category="behavioral",
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [_ext("up", "2026-09-01T12:00:00+00:00")]}

    out = run_session_facets({})

    row = facets.rows["c1"]
    assert out["feedback_refreshed"] == 1
    assert row["task_succeeded"] is True
    assert row["success_signal_source"] == "external_outcome"
    assert row["failure_type"] == "" and row["failure_category"] is None


def test_the_sweep_lets_a_human_thumbs_down_beat_an_external_success(monkeypatch):
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(facets, "c1")
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {
        "c1": [
            {"verdict": "down", "source": "user"},
            _ext("up", "2026-09-01T12:00:00+00:00"),
        ]
    }

    run_session_facets({})

    row = facets.rows["c1"]
    assert row["task_succeeded"] is False
    assert row["success_signal_source"] == "explicit_feedback"


def test_an_external_verdict_row_keeps_the_models_own_diagnosis_on_a_flip(monkeypatch):
    """A row a previous sweep decided by ``external_outcome`` stored either
    the model's failure fields or the rung's default — both are safe to carry
    forward, exactly like ``explicit_feedback``."""
    import app.worker.kinds_session_facets as mod

    facets, marks = _enable(monkeypatch, mod)
    monkeypatch.setattr(mod, "_iter_chat_conversations", lambda **kw: [])
    _stored(
        facets,
        "c1",
        task_succeeded=False,
        failure_type="misunderstanding",
        failure_detail="Fixed the wrong bug.",
        failure_category="behavioral",
        success_signal_source="external_outcome",
    )
    marks.feedback.updated = [("c1", _feedback_at(0))]
    marks.feedback.by_session = {"c1": [_ext("down", "2026-09-01T12:00:00+00:00", "reverted")]}

    run_session_facets({})

    row = facets.rows["c1"]
    assert row["failure_type"] == "misunderstanding"
    assert row["failure_detail"] == "Fixed the wrong bug."


def test_a_late_report_on_an_older_run_does_not_hide_a_newer_runs_failure():
    """Run A's PR merges on Wednesday, after run B's PR was closed unmerged on
    Tuesday. Report time says nothing about which work superseded which, so
    B's failure still counts: the conversation did not fully land."""
    conv = dict(
        _CONV,
        feedback_json=[
            _ext("down", "2026-09-02T09:00:00+00:00", "pr_closed", run="run_b"),
            _ext("up", "2026-09-03T09:00:00+00:00", "pr_merged", run="run_a"),
        ],
    )
    assert record_from_conversation(conv).external_outcome_rating == -1


def test_every_run_succeeding_is_a_success():
    conv = dict(
        _CONV,
        feedback_json=[
            _ext("up", "2026-09-02T09:00:00+00:00", "pr_merged", run="run_b"),
            _ext("down", "2026-09-01T09:00:00+00:00", "pr_closed", run="run_a"),
            _ext("up", "2026-09-03T09:00:00+00:00", "custom", run="run_a"),
        ],
    )
    assert record_from_conversation(conv).external_outcome_rating == 1


def test_a_legacy_row_without_a_run_groups_on_its_own():
    legacy = _ext("up", "2026-09-01T09:00:00+00:00")
    legacy["user_id"] = "external:pr_merged"
    conv = dict(_CONV, feedback_json=[legacy])
    assert record_from_conversation(conv).external_outcome_rating == 1
