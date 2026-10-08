"""The audit's operator-facing surface, without a database.

The SQL half lives in ``tests/db_pg/test_facts_fragmentation_report_pg.py``.
What matters here is that the tool is usable and safe to hand around: it
fails clearly rather than cryptically when misconfigured, and ``--redact``
really does remove the client names from output an operator might paste
into a ticket.
"""

from __future__ import annotations

import json

from scripts.facts_fragmentation_report import main, redact_report, render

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
        "skipped_blocks": 1,
        "unknown_evidence_clusters": 0,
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
            "skipped_blocks": [{"key": "token:client:acme", "size": 900}],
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
    out = render(_REPORT, redact=True, salt=b"fixed")
    assert "acme" not in out
    # The type survives — it is the useful, non-identifying half.
    assert "client:<" in out


def test_redaction_is_stable_within_one_report_so_a_cluster_is_readable():
    first = render(_REPORT, redact=True, salt=b"fixed")
    second = render(_REPORT, redact=True, salt=b"fixed")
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


# ---------------------------------------------------------------------------
# Redaction, skipped blocks and argument validation (#2752).
# ---------------------------------------------------------------------------


def test_redaction_is_salted_so_names_cannot_be_recovered_offline():
    """An unsalted digest of a short slug is trivially reversed with a
    wordlist, which defeats the point of a shareable report."""
    a = render(_REPORT, redact=True, salt=b"salt-one")
    b = render(_REPORT, redact=True, salt=b"salt-two")
    assert a != b


def test_json_output_is_redacted_when_redact_is_set():
    """`--redact` exists so the report can leave the operators. The JSON
    file is the artefact most likely to be attached to a ticket, so it must
    not be the one that still carries every real client name.
    """
    redacted = redact_report(_REPORT, salt=b"fixed")
    blob = json.dumps(redacted)
    assert "acme" not in blob
    # Still usable as a report.
    assert redacted["totals"]["redundant_facts"] == 3


def test_redacted_json_hides_collection_ids_too():
    blob = json.dumps(redact_report(_REPORT, salt=b"fixed"))
    assert "col_a" not in blob and "col_b" not in blob


def test_redacted_json_hides_skipped_block_keys():
    # A block key is a token drawn from real names.
    blob = json.dumps(redact_report(_REPORT, salt=b"fixed"))
    assert "token:client:acme" not in blob


def test_render_warns_when_candidate_blocks_were_skipped():
    out = render(_REPORT, redact=False)
    assert "skipped" in out.lower()
    assert "incomplete" in out.lower()


def test_a_negative_sample_is_rejected(capsys):
    assert main(["--dsn", "postgresql://unused", "--sample", "-1"]) == 2
    assert "sample" in capsys.readouterr().err


def test_a_negative_max_block_is_rejected(capsys):
    assert main(["--dsn", "postgresql://unused", "--max-block", "-5"]) == 2
    assert "max-block" in capsys.readouterr().err


def test_an_empty_tier_list_is_rejected(capsys):
    """`--tiers ''` used to validate cleanly and then report no
    fragmentation at all — a failed audit that looks like a clean one."""
    assert main(["--dsn", "postgresql://unused", "--tiers", ""]) == 2
    assert "tier" in capsys.readouterr().err


def test_render_states_that_missed_now_is_a_lower_bound():
    """The baseline models the ingest RULES, not the whole ingest path
    (the per-fact candidate cap and minting order are not reconstructible
    from a snapshot). Saying so keeps the number honest in the direction
    that understates the case for building a resolver.
    """
    out = render(_REPORT, redact=False)
    assert "LOWER bound" in out


# ---------------------------------------------------------------------------
# Clean JSON failure and the --tiers contract (#2752).
# ---------------------------------------------------------------------------


def test_an_unwritable_json_path_fails_cleanly(tmp_path):
    """The command contract is "exit 2 with a concise error" for anything
    that stops the audit producing its output. A missing parent directory,
    denied permission or a full disk used to escape the handler and print a
    traceback with exit 1.
    """
    from scripts.facts_fragmentation_report import write_json

    problem = write_json(str(tmp_path / "no-such-dir" / "report.json"), {"a": 1})
    assert problem is not None
    assert "report.json" in problem


def test_a_writable_json_path_reports_no_problem(tmp_path):
    from scripts.facts_fragmentation_report import write_json

    target = tmp_path / "report.json"
    assert write_json(str(target), {"a": 1}) is None
    assert json.loads(target.read_text())["a"] == 1


def test_tiers_help_says_it_selects_rather_than_reorders():
    """`--tiers` takes a list, and a reader could reasonably expect the
    order to set precedence. It does not: `classify` returns the strongest
    rule that fires, which is a property of the rules, not of the flag, and
    the cumulative breakdown always follows the built-in trust order. The
    help has to say so rather than leave it to be discovered.
    """
    from scripts.facts_fragmentation_report import _TIERS_HELP

    assert "select" in _TIERS_HELP.lower()
    assert "order" in _TIERS_HELP.lower()
    assert "ignored" in _TIERS_HELP.lower()
