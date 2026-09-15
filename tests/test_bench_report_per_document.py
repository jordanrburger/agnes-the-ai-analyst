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
