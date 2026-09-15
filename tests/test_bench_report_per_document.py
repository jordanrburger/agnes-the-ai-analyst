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
