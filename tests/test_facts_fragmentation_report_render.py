"""The audit's operator-facing surface, without a database.

The SQL half lives in ``tests/db_pg/test_facts_fragmentation_report_pg.py``.
What matters here is that the tool is usable and safe to hand around: it
fails clearly rather than cryptically when misconfigured, and ``--redact``
really does remove the client names from output an operator might paste
into a ticket.
"""

from __future__ import annotations

from scripts.facts_fragmentation_report import main, render

_REPORT = {
    "tiers": ["exact_core"],
    "totals": {
        "facts": 100,
        "aliases": 104,
        "clusters": 2,
        "redundant_facts": 3,
        "cross_collection_clusters": 1,
        "missed_by_current_rules": 1,
        "already_proposed_edges": 7,
        "fragmentation_rate": 0.03,
    },
    "by_type": {
        "client": {
            "aliases": 60,
            "facts": 60,
            "clusters": 2,
            "redundant_facts": 3,
            "fragmentation_rate": 0.05,
            "largest_cluster": 3,
            "missed_by_current_rules": 1,
            "cross_collection_clusters": 1,
            "already_proposed_edges": 7,
            "redundant_facts_by_tier": {"exact_core": 3},
            "samples": [
                {
                    "aliases": ["client:acme", "client:acme-corp", "client:acme-corporation"],
                    "facts": 3,
                    "collections": ["col_a", "col_b"],
                }
            ],
        }
    },
}


def test_render_reports_the_headline_numbers():
    out = render(_REPORT, redact=False)
    assert "TOTAL" in out
    assert "3.0%" in out
    assert "possible_duplicate_of edges already in the graph: 7" in out


def test_render_shows_real_names_by_default():
    out = render(_REPORT, redact=False)
    assert "client:acme-corporation" in out


def test_redact_removes_every_entity_name():
    out = render(_REPORT, redact=True)
    assert "acme" not in out
    # The type survives — it is the useful, non-identifying half.
    assert "client:<" in out


def test_redaction_is_stable_so_a_cluster_is_still_readable():
    first = render(_REPORT, redact=True)
    second = render(_REPORT, redact=True)
    assert first == second


def test_render_tolerates_an_unavailable_baseline_comparison():
    report = {
        **_REPORT,
        "totals": {**_REPORT["totals"], "missed_by_current_rules": None},
        "by_type": {"client": {**_REPORT["by_type"]["client"], "missed_by_current_rules": None}},
    }
    assert "-" in render(report, redact=False)


def test_missing_dsn_fails_with_a_clear_message(capsys, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main([]) == 2
    assert "no DSN" in capsys.readouterr().err


def test_an_unknown_tier_is_rejected_before_connecting(capsys):
    assert main(["--dsn", "postgresql://unused", "--tiers", "vibes"]) == 2
    err = capsys.readouterr().err
    assert "unknown tier" in err
    assert "exact_core" in err
