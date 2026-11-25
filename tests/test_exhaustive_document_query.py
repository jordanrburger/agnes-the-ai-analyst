import hashlib
import json
from dataclasses import replace

import pytest

from src.ingest.exhaustive import (
    EvidenceDocument,
    EvidenceSnapshot,
    ExhaustiveQuery,
    execute_exhaustive_query,
)
from src.ingest.reviewed_text_evidence import (
    InvalidReviewedEvidence,
    load_review_manifest,
    reviewed_query_schema,
    reviewed_table_rows,
    reviewed_text_evidence,
)


def table(name, *lines):
    return "\n".join([f"```agnes-evidence-v1 {name}", *lines, "```"])


def snapshot(*documents):
    return EvidenceSnapshot(
        "snapshot-token", tuple(EvidenceDocument(str(i), f"rev-{i}", s) for i, s in enumerate(documents)), True
    )


def run(query, *documents):
    return execute_exhaustive_query(query, snapshot(*documents), lambda _: True)


def test_exact_sum_deduplicates_business_keys_and_uses_latest_versions_with_traceable_evidence():
    header = "invoice,amount,amount_unit,sequence"
    query = ExhaustiveQuery("sum", "invoices", "invoice", "amount", "CZK", version_field="sequence")
    old = table("invoices", header, "i,9,CZK,1", "i,3,CZK,1")
    current = table("invoices", header, "i,999999999999999999999999.000000000001,CZK,2", "j,-0.000000000002,CZK,1")
    result = run(query, old, current, current)
    assert result.status == "complete"
    assert (result.total, result.unit) == ("999999999999999999999998.999999999999", "CZK")
    assert len(result.items) == 2
    for item in result.items:
        (citation,) = item.citations
        assert citation.file_id == "1" and citation.revision == "rev-1"
        assert citation.quote == current.splitlines()[citation.line - 1]


def test_quotes_commas_empty_table_and_distinct_lists():
    query = ExhaustiveQuery("list", "clients", "id", "name")
    assert run(query, table("clients", "id,name")).status == "complete"
    document = table("clients", "id,name", '1,"Name, Inc."', '2,"Name, Inc."')
    result = run(query, document)
    assert result.status == "complete"
    assert [item.values for item in result.items] == [("Name, Inc.",)]


def test_exact_scope_selects_current_versions_and_needs_every_requested_value():
    invoices = table(
        "invoices",
        "invoice,campaign,amount,amount_unit,version",
        "a,First,10,USD,1",
        "b,Second,20,USD,1",
        "blank,,40,USD,1",
        "change,First,50,USD,1",
        "change,Other,55,USD,2",
    )
    query = ExhaustiveQuery(
        "sum",
        "invoices",
        "invoice",
        "amount",
        "USD",
        version_field="version",
        where_field="campaign",
        where_values=("First", "Second"),
    )
    result = run(query, invoices)
    assert (result.status, result.total) == ("complete", "30")
    assert [entry.citations[0].quote for entry in result.items] == ["a,First,10,USD,1", "b,Second,20,USD,1"]
    partial = run(replace(query, where_values=("First", "Missing")), invoices)
    assert (partial.status, partial.reason, partial.total, partial.items) == (
        "incomplete",
        "missing_evidence_filter_value",
        None,
        (),
    )


def test_equal_spreadsheet_rows_with_different_amount_types_are_incomplete():
    from src.ingest.workbook_evidence import WorkbookCell, WorkbookEvidence, WorkbookRow, WorkbookSheet

    def workbook(file_id, amount_type):
        row = WorkbookRow(
            number=2,
            cells=(
                WorkbookCell(reference="A2", value="0001", kind="text"),
                WorkbookCell(reference="B2", value="9", kind=amount_type),
                WorkbookCell(reference="C2", value="CZK", kind="text"),
            ),
        )
        sheet = WorkbookSheet(name="costs", title="Costs", headers=("key", "cost", "currency"), rows=(row,))
        evidence = WorkbookEvidence(source_sha256="a" * 64, status="ready", sheets=(sheet,))
        return EvidenceDocument(file_id, "rev", "# Search text", table_evidence=evidence)

    query = ExhaustiveQuery("sum", "costs", "key", "cost", "CZK", unit_field="currency")
    for first, second in (("number", "text"), ("text", "number")):
        snap = EvidenceSnapshot("fixture", (workbook("one", first), workbook("two", second)), True)
        result = execute_exhaustive_query(query, snap, lambda _: True)
        assert result.status == "incomplete" and result.reason == "conflicting_records" and result.total is None


@pytest.mark.parametrize(
    "extra",
    [
        "prose outside the declared schema",
        "```agnes-evidence-v1 invoices\nid,amount,amount_unit\n2,0.2,USD",
        table("invoices", "id,amount,amount_unit", "2,0.2"),
        table("invoices", "id,amount,amount", "2,0.2,0.3"),
        table("invoices", "id,amount,amount_unit", "2,0.2,EUR"),
        table("invoices", "id,amount,amount_unit", "2,NaN,USD"),
        table("invoices", "id,amount,amount_unit", "1,9,USD"),
    ],
)
def test_partial_malformed_mixed_or_conflicting_source_never_publishes_subtotal(extra):
    result = run(
        ExhaustiveQuery("sum", "invoices", "id", "amount", unit="USD"),
        table("invoices", "id,amount,amount_unit", "1,0.1,USD"),
        extra,
    )
    assert result.status == "incomplete"
    assert result.items == () and result.total is None


def test_relationship_has_both_quotes_and_denies_unresolved_or_conflicting_keys():
    query = ExhaustiveQuery(
        "join", "links", "file", "client", join_table="clients", join_key="client", join_field="name"
    )
    left = table("links", "file,client", "invoice,co")
    right = table("clients", "client,name", "co,Company")
    result = run(query, left, right)
    assert result.status == "complete"
    (item,) = result.items
    assert item.values == ("invoice", "Company")
    assert [(c.file_id, c.quote) for c in item.citations] == [("0", "invoice,co"), ("1", "co,Company")]
    for hidden_or_ambiguous in (table("clients", "client,name"), table("clients", "client,name", "co,A", "co,B")):
        result = run(query, left, hidden_or_ambiguous)
        assert result.status == "incomplete"
        assert result.items == ()


def test_changed_access_to_any_document_even_a_noncontributor_withholds_all_results():
    included = table("primary", "id,x", "1,relevant")
    unrelated = table("unrelated", "id,y", "2,other")
    manifest = snapshot(included, unrelated)
    seen = []

    def recheck(s):
        seen.append(s)
        return False

    result = execute_exhaustive_query(ExhaustiveQuery("list", "primary", "id", "x"), manifest, recheck)
    assert seen == [manifest]
    assert (result.status, result.reason, result.items) == ("incomplete", "scope_unavailable", ())


def test_duplicate_manifest_unindexed_content_and_missing_snapshot_never_appear_complete():
    doc = EvidenceDocument("file", "rev", table("records", "key,v", "k,v"))
    for manifest in (
        EvidenceSnapshot("token", (doc, doc), True),
        EvidenceSnapshot("token", (doc,), False),
        EvidenceSnapshot("token", (EvidenceDocument("f", "r", doc.text, False),), True),
    ):
        result = execute_exhaustive_query(ExhaustiveQuery("list", "records", "key", "v"), manifest, lambda _: True)
        assert result.status == "incomplete"
        assert result.items == ()


def test_exceeding_response_bound_withholds_every_partial_item(monkeypatch):
    monkeypatch.setattr("src.ingest.exhaustive.MAX_RESULT_ITEMS", 1)
    result = run(ExhaustiveQuery("list", "t", "id", "v"), table("t", "id,v", "a,first", "b,second"))
    assert (result.status, result.reason, result.items) == ("incomplete", "budget_exceeded", ())


def test_failed_release_check_drops_results():
    def unavailable(_):
        raise RuntimeError("temporary read failure")

    result = execute_exhaustive_query(
        ExhaustiveQuery("list", "t", "id", "v"), snapshot(table("t", "id,v", "1,sensitive")), unavailable
    )
    assert (result.status, result.reason, result.items) == ("incomplete", "scope_unavailable", ())


def test_sum_from_a_source_html_table_through_shared_document_preparation(tmp_path):
    from src.ingest.document_preparation import preparation_with_table_evidence, prepare_document

    path = tmp_path / "invoices.html"
    raw = (
        "<h2>Faktury 2026</h2>\n<table>\n<tr><th>ID</th><th>Částka</th><th>Měna</th></tr>\n"
        "<tr><td>0001</td><td>0.10</td><td>USD</td></tr>\n"
        "<tr><td>0002</td><td>0.20</td><td>USD</td></tr>\n</table>\n"
    )
    path.write_text(raw, encoding="utf-8")
    prepare = preparation_with_table_evidence(prepare_document)
    prepared = prepare(path, "text/html")
    query = ExhaustiveQuery("sum", "faktury_2026", "id", "castka", unit="USD", unit_field="mena")
    doc = EvidenceDocument("f", "r", prepared.markdown, table_evidence=prepared.table_evidence, proof_required=True)
    result = execute_exhaustive_query(query, EvidenceSnapshot("s", (doc,), True), lambda _: True)
    assert result.status == "complete" and result.total == "0.30"
    assert [item.values for item in result.items] == [("0001", "0.10"), ("0002", "0.20")]
    for item in result.items:
        (citation,) = item.citations
        assert raw.splitlines()[citation.line - 1] == citation.quote
        assert citation.source_sha256 == hashlib.sha256(raw.encode()).hexdigest()


def test_csv_with_an_ambiguous_record_keeps_search_text_without_coverage(tmp_path):
    from src.ingest.document_preparation import preparation_with_table_evidence, prepare_document

    path = tmp_path / "invoices.csv"
    raw = 'ID,Amount,Currency\n00047,0.10,USD\n00048,"0.20,USD\nCorrection,voided,USD'
    path.write_text(raw, encoding="utf-8")
    prepared = preparation_with_table_evidence(prepare_document)(path, "text/csv")
    assert prepared.markdown == raw and prepared.table_evidence is None


def _load_manifest(tmp_path, *, tables, documents, **optional):
    body = {"version": 1, "connection_id": "source", "collection_id": "col", "tables": tables, "documents": documents}
    raw = json.dumps({**body, **optional}).encode()
    digest = hashlib.sha256(raw).hexdigest()
    directory = tmp_path / "document-evidence"
    directory.mkdir(exist_ok=True)
    (directory / f"{digest}.json").write_bytes(raw)
    return load_review_manifest(tmp_path, digest, "source", "col")


def test_reviewed_manifest_publishes_opt_in_schema_without_changing_evidence_rows(tmp_path):
    original = "Spring EU 17"
    revision = hashlib.sha256(original.encode()).hexdigest()
    tables = {
        "advertising": {"columns": ["campaign", "market", "rate"], "key": ["campaign", "market"], "numeric": ["rate"]},
        "private": {"columns": ["owner"]},
    }
    documents = {revision: {"advertising": [[[1, 0, 6], [1, 7, 9], [1, 10, 12]]], "private": []}}
    legacy = _load_manifest(tmp_path, tables=tables, documents=documents)
    assert reviewed_query_schema(legacy) == {}
    published = _load_manifest(
        tmp_path,
        tables=tables,
        documents=documents,
        planning={
            "advertising": {
                "title": "Slevy kampaní",
                "key": "record_id",
                "columns": {"record_id": "Campaign and market key", "rate": "Advertised discount"},
            }
        },
    )
    assert legacy.manifest_sha256 != published.manifest_sha256
    assert reviewed_query_schema(published) == {
        "advertising": {
            "title": "Slevy kampaní",
            "key": "record_id",
            "columns": [
                {"name": "record_id", "description": "Campaign and market key", "numeric": False},
                {"name": "rate", "description": "Advertised discount", "numeric": True},
            ],
        }
    }
    for manifest in (legacy, published):
        evidence = reviewed_text_evidence(manifest, revision, original)
        assert evidence is not None
        headers, (row,) = reviewed_table_rows(evidence, original, "advertising")
        assert headers == ("campaign", "market", "rate", "record_id")
        assert row.values == ("Spring", "EU", "17", '["Spring","EU"]')
    with pytest.raises(InvalidReviewedEvidence):
        _load_manifest(
            tmp_path,
            tables=tables,
            documents=documents,
            planning={"advertising": {"title": "Campaigns", "key": "campaign", "columns": {"campaign": "Campaign"}}},
        )


@pytest.mark.parametrize(
    "planning",
    [
        {"unknown": {"title": "Discounts", "key": "code", "columns": {"code": "Campaign code"}}},
        {"advertising": {"title": "Discounts", "key": "code", "columns": {"rate": "Discount"}}},
        {"advertising": {"title": "Discounts", "key": "record_id", "columns": {"record_id": "Generated key"}}},
        {"advertising": {"title": "Discounts\nCampaigns", "key": "code", "columns": {"code": "Campaign code"}}},
    ],
)
def test_reviewed_manifest_rejects_invalid_planning_metadata(tmp_path, planning):
    with pytest.raises(InvalidReviewedEvidence):
        _load_manifest(
            tmp_path,
            tables={"advertising": {"columns": ["code", "rate"]}},
            documents={"a" * 64: {"advertising": []}},
            planning=planning,
        )


@pytest.mark.parametrize("table_count,column_count,description", [(9, 1, "Code"), (2, 13, "Code"), (8, 3, "ž" * 160)])
def test_reviewed_manifest_bounds_planning_schema(tmp_path, table_count, column_count, description):
    columns = [f"column_{i}" for i in range(column_count)]
    tables = {f"table_{i}": {"columns": columns} for i in range(table_count)}
    planning = {
        name: {"title": "Discounts", "key": columns[0], "columns": dict.fromkeys(columns, description)}
        for name in tables
    }
    with pytest.raises(InvalidReviewedEvidence):
        _load_manifest(tmp_path, tables=tables, documents={"a" * 64: {next(iter(tables)): []}}, planning=planning)
