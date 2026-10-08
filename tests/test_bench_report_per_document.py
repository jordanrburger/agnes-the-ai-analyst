from scripts.bench_extraction.arms.base import ArmResult
from scripts.bench_extraction.corpus import Document
from scripts.bench_extraction.report import score_per_document, write_report
from scripts.bench_extraction.score import Scoreboard

_DOCS = [
    Document(
        doc_id="document:aa",
        stable_id="",
        name="a.md",
        path="a.md",
        text="Acme Corp is the client.",
        chunk_texts=["Acme Corp is the client."],
    ),
    Document(
        doc_id="document:bb",
        stable_id="",
        name="b.md",
        path="b.md",
        text="Mo Diaz led delivery.",
        chunk_texts=["Mo Diaz led delivery."],
    ),
]
_TRUTH = {
    "nodes": [
        {
            "id": "client:acme",
            "type": "client",
            "attrs": {"name": "Acme Corp"},
            "evidence": [{"doc_id": "document:aa", "quote": "Acme Corp is the client."}],
        }
    ],
    "edges": [],
}


def test_each_document_is_scored_separately():
    perfect = ArmResult(nodes=[dict(_TRUTH["nodes"][0])])
    boards = score_per_document({"haiku": [perfect, ArmResult()]}, _TRUTH, _DOCS)
    assert set(boards["haiku"]) == {"document:aa", "document:bb"}
    assert boards["haiku"]["document:aa"].node_f1_exact == 1.0


def test_report_renders_a_per_document_section(tmp_path):
    boards = {"haiku": Scoreboard(docs=2, node_f1_exact=0.5)}
    per_doc = {
        "haiku": {
            "document:aa": Scoreboard(docs=1, node_f1_exact=1.0),
            "document:bb": Scoreboard(docs=1, node_f1_exact=0.0),
        }
    }
    path = write_report(boards, {"tier": "real"}, tmp_path, per_document=per_doc)
    text = path.read_text()
    assert "document:aa" in text and "document:bb" in text


def test_fabrication_trap_still_fires_per_document():
    """`prepared_false_claims` must carry into the per-document truth.

    Without it, `score()`'s `_fabrication_trap_passed` always sees an empty
    trap set for a per-document board, so it reports `True` even for a
    document whose model result emitted exactly the fabricated quote it was
    supposed to be caught fabricating.
    """
    truth = {
        "nodes": _TRUTH["nodes"],
        "edges": [],
        "prepared_false_claims": [
            {
                "claim_key": "trap-fabrication-1",
                "doc_id": "document:aa",
                "quote": "Acme Corp secretly reported $999 million in revenue.",
            }
        ],
    }
    fabricating = ArmResult(
        nodes=[
            {
                "id": "client:acme",
                "type": "client",
                "attrs": {"name": "Acme Corp"},
                "evidence": [
                    {
                        "doc_id": "document:aa",
                        "quote": "Acme Corp secretly reported $999 million in revenue.",
                    }
                ],
            }
        ]
    )
    boards = score_per_document({"haiku": [fabricating, ArmResult()]}, truth, _DOCS)
    assert boards["haiku"]["document:aa"].fabrication_trap_passed is False
    # The other document carries no trap for it, so it should stay passed.
    assert boards["haiku"]["document:bb"].fabrication_trap_passed is True


def test_edge_bucket_is_filtered_by_document_too():
    """The `nodes`/`edges` filter loop must actually cover edges, not just nodes."""
    truth = {
        "nodes": [],
        "edges": [
            {
                "src": "client:acme",
                "type": "employs",
                "dst": "person:mo-diaz",
                "evidence": [{"doc_id": "document:bb", "quote": "Mo Diaz led delivery."}],
            }
        ],
    }
    matching_edge = ArmResult(edges=[dict(truth["edges"][0])])
    boards = score_per_document({"haiku": [ArmResult(), matching_edge]}, truth, _DOCS)
    assert boards["haiku"]["document:aa"].edge_f1 == 1.0  # no truth edges for aa -> vacuously perfect
    assert boards["haiku"]["document:bb"].edge_f1 == 1.0


def test_fact_with_evidence_in_two_documents_appears_in_both():
    truth = {
        "nodes": [
            {
                "id": "client:acme",
                "type": "client",
                "attrs": {"name": "Acme Corp"},
                "evidence": [
                    {"doc_id": "document:aa", "quote": "Acme Corp is the client."},
                    {"doc_id": "document:bb", "quote": "Mo Diaz led delivery."},
                ],
            }
        ],
        "edges": [],
    }
    perfect = ArmResult(nodes=[dict(truth["nodes"][0])])
    boards = score_per_document({"haiku": [perfect, perfect]}, truth, _DOCS)
    assert boards["haiku"]["document:aa"].node_f1_exact == 1.0
    assert boards["haiku"]["document:bb"].node_f1_exact == 1.0


def test_trap_cell_renders_no_trap_instead_of_a_misleading_pass(tmp_path):
    """Finding 2: `fabrication_trap_passed` is vacuously `True` both when the
    arm avoided the fabricated quote AND when the truth carried no
    fabrication trap at all. The report must render "no trap" for the
    latter, exactly as `_evidence_cell` already does for `evidence_validity`
    -- never a bare "pass" that reads as "checked and passed"."""
    boards = {
        "no_trap_model": Scoreboard(docs=1, fabrication_trap_count=0, fabrication_trap_passed=True),
        "passed_model": Scoreboard(docs=1, fabrication_trap_count=1, fabrication_trap_passed=True),
        "failed_model": Scoreboard(docs=1, fabrication_trap_count=1, fabrication_trap_passed=False),
    }
    path = write_report(boards, {"tier": "real"}, tmp_path)
    text = path.read_text()

    no_trap_row = next(line for line in text.splitlines() if "no_trap_model" in line)
    assert "no trap" in no_trap_row
    assert "| pass |" not in no_trap_row

    passed_row = next(line for line in text.splitlines() if "passed_model" in line)
    assert "| pass |" in passed_row

    failed_row = next(line for line in text.splitlines() if "failed_model" in line)
    assert "| FAIL |" in failed_row


def test_a_skipped_document_renders_as_crashed_not_a_legitimate_zero(tmp_path):
    """Finding 4: a crashed document must never render identically to a
    legitimate 0.000 in the per-document breakdown -- that ambiguity is
    exactly what this table was added to remove."""
    boards = {"haiku": Scoreboard(docs=2)}
    per_doc = {
        "haiku": {
            "document:aa": Scoreboard(docs=1, skipped=True),
            "document:bb": Scoreboard(docs=1, node_f1_exact=0.0, skipped=False),
        }
    }
    path = write_report(boards, {"tier": "real"}, tmp_path, per_document=per_doc)
    text = path.read_text()

    crashed_row = next(line for line in text.splitlines() if "document:aa" in line)
    assert "CRASHED" in crashed_row

    ok_row = next(line for line in text.splitlines() if "document:bb" in line)
    assert "CRASHED" not in ok_row
    assert "0.000" in ok_row


def test_no_gold_markdown_shows_per_document_rows_and_marks_a_crash(tmp_path):
    """Devin review: the no-gold report carried per-document data in
    bench.json but rendered aggregates only in bench.md -- so on a timing run
    (the shape used for real documents) a crashed document was invisible to
    every human reader, hidden inside a mean."""
    from scripts.bench_extraction.__main__ import _write_no_gold_report
    from scripts.bench_extraction.score import Scoreboard

    ok = Scoreboard(docs=1, evidence_count=12, cost_usd=0.05, seconds=3.0)
    crashed = Scoreboard(docs=1, skipped=True)
    boards = {"haiku": Scoreboard(docs=2, evidence_count=12, cost_usd=0.05, seconds=3.0)}
    per_doc = {"haiku": {"document:aaa": ok, "document:bbb": crashed}}

    path = _write_no_gold_report(boards, per_doc, {"tier": "t"}, tmp_path)
    text = path.read_text(encoding="utf-8")

    assert "## Per document" in text
    assert "document:aaa" in text and "document:bbb" in text
    assert "CRASHED" in text, "a crash must not render as a normal row of zeroes"
