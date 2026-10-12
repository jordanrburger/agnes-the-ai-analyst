from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.corporate_memory.candidates import candidate_item_id
from src.corporate_memory.overlay import OverlayError, apply_overlay, build_overlay

T = datetime(2026, 10, 9, tzinfo=UTC)


def _item(item_id, statement, revision=1, domains=("d1",)):
    return {
        "id": item_id, "status": "active", "revision": revision, "title": item_id, "statement": statement,
        "entities": [], "audience": "all", "domain_ids": list(domains), "updated_at": T, "proposal_id": None,
    }


def _proposal(action, statement="", target=None, losers=(), pid="prop_1", support=2):
    return {
        "id": pid, "target_kind": "memory", "action": action, "target_id": target, "status": "evaluating",
        "subject": "bench", "support_distinct_users": support, "created_at": T,
        "payload": {"title": "Bench", "statement": statement, "domain_ids": ["d1"], "audience": "all",
                    "conflict_item_ids": list(losers)},
    }


OLD = _item("mi_bench", "Bench is anyone with zero billable hours.", revision=3)
OTHER = _item("mi_fy", "The fiscal year starts in July.")


def test_create_adds_the_candidate():
    overlay = build_overlay([_proposal("create", "Bench is the is_bench flag.")], {})
    rows = apply_overlay([OLD, OTHER], overlay)
    added = [r for r in rows if r["id"] == candidate_item_id("prop_1")]
    assert added and added[0]["statement"] == "Bench is the is_bench flag." and added[0]["revision"] == 1
    assert overlay.support[candidate_item_id("prop_1")] == 2


def test_update_replaces_the_delivered_revision_and_never_shows_both():
    overlay = build_overlay([_proposal("update", "Bench is the is_bench flag.", target="mi_bench")], {"mi_bench": OLD})
    rows = apply_overlay([OLD, OTHER], overlay)
    statements = [r["statement"] for r in rows]
    assert "Bench is the is_bench flag." in statements
    assert OLD["statement"] not in statements
    assert next(r for r in rows if r["id"] == "mi_bench")["revision"] == 4


def test_retire_removes_the_target():
    overlay = build_overlay([_proposal("retire", target="mi_bench")], {"mi_bench": OLD})
    assert [r["id"] for r in apply_overlay([OLD, OTHER], overlay)] == ["mi_fy"]


def test_resolve_conflict_delivers_the_resolution_and_drops_the_loser():
    loser = _item("mi_bench_old", "Bench is anyone under 20% utilisation.")
    overlay = build_overlay(
        [_proposal("resolve_conflict", "Bench is the is_bench flag.", target="mi_bench", losers=["mi_bench_old"])],
        {"mi_bench": OLD, "mi_bench_old": loser},
    )
    rows = apply_overlay([OLD, loser, OTHER], overlay)
    assert {r["id"] for r in rows} == {"mi_bench", "mi_fy"}
    assert next(r for r in rows if r["id"] == "mi_bench")["statement"] == "Bench is the is_bench flag."


def test_no_overlay_is_the_identity():
    assert apply_overlay([OLD, OTHER], None) == [OLD, OTHER]


@pytest.mark.parametrize(
    ("proposals", "current", "code"),
    [
        ([{**_proposal("create", "x"), "target_kind": "semantic_model"}], {}, "not_a_memory_proposal"),
        ([_proposal("update", "x", target="mi_gone")], {}, "target_not_active"),
        (
            [_proposal("update", "x", target="mi_bench"), _proposal("retire", target="mi_bench", pid="prop_2")],
            {"mi_bench": OLD},
            "overlapping_proposals",
        ),
    ],
)
def test_overlays_that_cannot_be_built_are_refused(proposals, current, code):
    with pytest.raises(OverlayError) as exc:
        build_overlay(proposals, current)
    assert exc.value.code == code


def test_the_fingerprint_moves_with_the_candidate_text():
    a = build_overlay([_proposal("create", "Bench is the is_bench flag.")], {})
    b = build_overlay([_proposal("create", "Bench is the is_bench column.")], {})
    assert a.fingerprint() != b.fingerprint()
