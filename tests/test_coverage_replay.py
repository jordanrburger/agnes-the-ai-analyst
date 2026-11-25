from connectors.sharepoint.facts_coverage import coverage_manifest
from scripts.eval.coverage_check import ReplaySetup, StoredDocument, replay_document, summarize

TEXT = (
    "# Staff\n\n"
    "Ann Lee leads the Berlin office with 40 employees.\n\n"
    "| Name | Office | Budget |\n"
    "| --- | --- | --- |\n"
    "| Ann Lee | Berlin | $1,200 |\n"
    "| Bo Park | Prague | $900 |\n\n"
    "Contract ACME-2041 was signed by J. Novak."
)

NODES = [
    {
        "id": "person:ann-lee",
        "type": "person",
        "attrs": {"name": "Ann Lee", "budget": 1200},
        "evidence": [{"quote": "| Ann Lee | Berlin | $1,200 |"}],
    },
    {"id": "office:berlin", "type": "office", "attrs": {"name": "Berlin"}, "evidence": [{"quote": "Berlin office"}]},
]
EDGES = [
    {
        "src": "person:ann-lee",
        "type": "leads",
        "dst": "office:berlin",
        "attrs": {},
        "evidence": [{"quote": "Ann Lee leads the Berlin office"}],
    }
]


def _stored() -> tuple[StoredDocument, dict[str, str]]:
    aliases = {"f_ann": "person:ann-lee", "f_berlin": "office:berlin"}
    claims = [
        {
            "fact_id": "f_ann",
            "node_type": "person",
            "attrs": '{"name": "Ann Lee", "budget": 1200}',
            "quote": NODES[0]["evidence"][0]["quote"],
        },
        {"fact_id": "f_berlin", "node_type": "office", "attrs": {"name": "Berlin"}, "quote": "Berlin office"},
        {
            "edge_id": "e_1",
            "src": "f_ann",
            "dst": "f_berlin",
            "edge_type": "leads",
            "attrs": {},
            "quote": "Ann Lee leads the Berlin office",
        },
    ]
    return StoredDocument("file-1", "doc-1", "col-1", TEXT.split("\n\n", 1), claims), aliases


def test_replay_rebuilds_the_extraction_time_manifest() -> None:
    stored, aliases = _stored()
    setup = ReplaySetup("claude-haiku-5-5", "system", [], 120_000, 150_000)
    record, usage = replay_document(stored, aliases, setup, None, offsets=True)
    expected = coverage_manifest(TEXT, NODES, EDGES)
    assert usage is None
    assert record["flag_counts"] == expected["flag_counts"]
    assert record["flags"] == sorted([f["kind"], f["start"], f["end"]] for f in expected["flags"])
    assert (record["rows"], record["rows_quoted"], record["rows_tied"]) == (2, 1, 1)
    assert record["possibly_truncated"] is False and record["aliases_missing"] == 0

    summary = summarize([record])
    assert summary["layouts"]["distinct"] == 1
    assert summary["layouts"]["top_rows_share"] == 1.0
    assert summary["tables_kept_nothing"]["tables"] == 0
    assert summary["overall"]["documents_flagged"] == 1
