from __future__ import annotations

from datetime import UTC, datetime

from src.artifacts.decision_suggestions import _relevant_threads, build_prompt, clamp_drafts, drop_recorded
from src.artifacts.pages import home_page_id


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


class _Repo:
    def __init__(self, versions):
        self._versions = versions

    def list_versions(self, artifact_id):
        return self._versions


class _Comments:
    def __init__(self, threads):
        self._threads = threads

    def list_threads(self, artifact_id, page_id=None):
        return [t for t in self._threads if page_id is None or t.get("page_id") == page_id]


class _Svc:
    def __init__(self, versions, threads):
        self.repo = _Repo(versions)
        self.comments = _Comments(threads)


def _at(day):
    return datetime(2026, 9, day, tzinfo=UTC)


HOME = home_page_id("a")


def _dismissed(tid, version, day, page_id=HOME):
    return {"id": tid, "status": "dismissed", "version_number": version, "status_at": _at(day), "page_id": page_id}


def test_a_dismissal_counts_for_a_version_only_if_made_before_the_next_one_was_published():
    versions = [
        {"number": 1, "state": "live", "reserved_at": _at(1), "finalized_at": _at(2)},
        {"number": 2, "state": "live", "reserved_at": _at(5), "finalized_at": _at(10)},
    ]
    threads = [
        _dismissed("early", 1, 7),
        _dismissed("late", 1, 15),
        {
            "id": "addr",
            "status": "addressed",
            "version_number": 1,
            "addressed_in_version": 1,
            "status_at": _at(20),
            "page_id": HOME,
        },
        _dismissed("decoy", 1, 7, page_id="ap_page"),
        {
            "id": "decoy-addr",
            "status": "addressed",
            "version_number": 1,
            "addressed_in_version": 1,
            "status_at": _at(20),
            "page_id": "ap_page",
        },
    ]
    chosen = _relevant_threads(_Svc(versions, threads), "a", 1)
    assert [t["id"] for t in chosen] == ["early", "addr"]


def test_every_dismissal_on_the_newest_version_counts():
    versions = [{"number": 1, "state": "live", "reserved_at": _at(1), "finalized_at": _at(2)}]
    chosen = _relevant_threads(_Svc(versions, [_dismissed("any", 1, 30)]), "a", 1)
    assert [t["id"] for t in chosen] == ["any"]


def test_the_prompt_lists_recorded_decisions_as_do_not_propose_again():
    recorded = [{"title": "Business class", "statement": "Allowed on long flights."}]
    prompt = build_prompt("Policy", 2, note="Changed", diff="", document="", threads=[], recorded=recorded)
    assert "<already_recorded>" in prompt and "Business class: Allowed on long flights." in prompt
    assert "<already_recorded>" not in build_prompt("Policy", 2, note="Changed", diff="", document="", threads=[])


def test_drafts_matching_a_recorded_title_are_dropped():
    recorded = [{"title": "Business class allowed", "source_thread_ids": ["pct_1"]}]
    drafts = [
        _draft(title="Business-class allowed!", source_thread_ids=[]),
        _draft(title="Business class is allowed", source_thread_ids=["pct_1"]),
        _draft(title="Hotel cap raised", source_thread_ids=["pct_2"]),
    ]
    assert [d["title"] for d in drop_recorded(drafts, recorded)] == ["Hotel cap raised"]


def test_non_latin_titles_are_compared_too():
    recorded = [{"title": "承認する", "source_thread_ids": []}]
    drafts = [_draft(title="承認する", source_thread_ids=[]), _draft(title="却下する", source_thread_ids=[])]
    assert [d["title"] for d in drop_recorded(drafts, recorded)] == ["却下する"]


def test_older_recorded_decisions_stay_in_the_prompt_as_titles():
    recorded = [{"title": f"Decision {n}", "statement": "text"} for n in range(60)]
    prompt = build_prompt("Policy", 2, note="Changed", diff="", document="", threads=[], recorded=recorded)
    assert "- Decision 59\n" in prompt and "Decision 59: text" not in prompt and "Decision 0: text" in prompt
