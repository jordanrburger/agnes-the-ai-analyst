from __future__ import annotations

from src.brain_pages.audit import AUDIT_SCHEMA, parse_findings, writer_findings

RECORD = {
    "order": ["bs_a", "bs_b"],
    "in_short": 1,
    "sentences": {
        "bs_a": {"text": "MRR is in EUR.", "item_ids": ["i1"]},
        "bs_b": {"text": "MRR comes from finance.", "item_ids": ["i2"]},
    },
    "items": {"i1": 1, "i2": 3},
}


def test_unknown_sentence_ids_in_findings_dropped():
    answer = {
        "unsupported": ["bs_a", "bs_zzz"],
        "dropped_item_ids": ["i2", "i9"],
        "blended": ["title"],
        "repeated": ["bs_b", "bs_b"],
    }
    assert parse_findings(answer, RECORD) == {
        "unsupported": ["bs_a"],
        "dropped_item_ids": ["i2"],
        "blended": [],
        "repeated": ["bs_b"],
    }


def test_malformed_answer_is_a_failed_audit():
    assert parse_findings({"unsupported": "bs_a"}, RECORD) is None
    assert parse_findings(None, RECORD) is None
    assert set(AUDIT_SCHEMA["required"]) == {"unsupported", "dropped_item_ids", "blended", "repeated"}


def test_writer_findings_name_the_sentence_text_not_its_id():
    found = writer_findings(
        {"unsupported": ["bs_a"], "dropped_item_ids": ["i2"], "blended": [], "repeated": ["bs_gone"]}, RECORD
    )
    assert {"problem": "a claim the facts do not back", "sentence": "MRR is in EUR."} in found
    assert {"problem": "the page leaves out this item's fact", "item_id": "i2"} in found
    assert len(found) == 2 and "bs_a" not in str(found)
