from __future__ import annotations

from src.artifacts.decision_suggestions import MAX_DRAFTS, build_prompt, clamp_drafts


def _draft(**over):
    return {
        "title": "Business class",
        "statement": "Long flights.",
        "rationale": "Review.",
        "outcome": "accepted",
        "source_thread_ids": ["pct_1"],
        **over,
    }


def test_clamp_keeps_only_cited_threads_the_model_was_shown():
    out = clamp_drafts({"decisions": [_draft(source_thread_ids=["pct_1", "pct_x", "pct_1"])]}, {"pct_1"})
    assert out[0]["source_thread_ids"] == ["pct_1"]


def test_clamp_defaults_a_bad_outcome_and_drops_untitled_or_malformed_drafts():
    out = clamp_drafts({"decisions": [_draft(outcome="maybe"), _draft(title="  "), "nope", None]}, {"pct_1"})
    assert [d["outcome"] for d in out] == ["accepted"]


def test_clamp_caps_the_number_and_the_text():
    many = [_draft(title=f"D{i}", statement="x" * 5000) for i in range(MAX_DRAFTS + 4)]
    out = clamp_drafts({"decisions": many}, set())
    assert len(out) == MAX_DRAFTS and len(out[0]["statement"]) == 2000


def test_clamp_survives_an_unusable_answer():
    assert clamp_drafts(None, set()) == []
    assert clamp_drafts({"decisions": "x"}, set()) == []


def test_the_prompt_carries_thread_ids_and_fences_the_material():
    thread = {
        "id": "pct_1",
        "status": "addressed",
        "title": None,
        "selector": {"exact": "Economy"},
        "body": "Allow business class.",
        "status_note": None,
    }
    prompt = build_prompt("Policy", 2, note="Changed", diff="+Business", document="", threads=[thread])
    assert "[thread pct_1]" in prompt and "<diff>" in prompt and "<resolved_comments>" in prompt
    assert "<document>" not in prompt
