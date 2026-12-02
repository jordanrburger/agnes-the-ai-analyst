import hashlib
import json
import re
from dataclasses import replace

import pytest

from src.ingest.document_calculations import ApprovedCalculationSelection
from src.ingest.exhaustive import (
    EvidenceDocument,
    EvidenceSnapshot,
    ExhaustiveQuery,
    execute_exhaustive_query,
)
from src.ingest.reviewed_text_evidence import (
    InvalidReviewedEvidence,
    load_review_manifest,
    resolve_reviewed_calculation,
    reviewed_calculation_evidence_matches,
    reviewed_calculations,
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


def _load_manifest(tmp_path, *, tables, documents, connection_id="source", collection_id="col", **optional):
    body = {
        "version": 1,
        "connection_id": connection_id,
        "collection_id": collection_id,
        "tables": tables,
        "documents": documents,
    }
    raw = json.dumps({**body, **optional}).encode()
    digest = hashlib.sha256(raw).hexdigest()
    directory = tmp_path / "document-evidence"
    directory.mkdir(exist_ok=True)
    (directory / f"{digest}.json").write_bytes(raw)
    return load_review_manifest(tmp_path, digest, connection_id, collection_id)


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


def test_reviewed_calculations_resolve_list_sum_and_join_from_public_receipts(tmp_path, monkeypatch):
    source = "A 17 percent\nB 29 percent\nA Boot\nB Pole\nBoot Alpine\nPole Summit"
    revision = hashlib.sha256(source.encode()).hexdigest()
    tables = {
        "discounts": {"columns": ["campaign", "amount", "unit"], "numeric": ["amount"], "key": ["campaign"]},
        "campaign_products": {"columns": ["campaign", "product"], "key": ["campaign", "product"]},
        "product_lines": {"columns": ["product", "line"], "key": ["product"]},
    }
    rows = [[(n, *word.span()) for word in re.finditer(r"\S+", line)] for n, line in enumerate(source.splitlines(), 1)]
    documents = {revision: dict(zip(tables, (rows[:2], rows[2:4], rows[4:]), strict=True))}
    configurations = {
        "products": {
            "title": "Campaign products",
            "query": {"operation": "list", "table": "campaign_products", "key": "record_id", "field": "product"},
        },
        "total_discounts": {
            "title": "Total advertised discount",
            "selection": "Campaign names",
            "additional_collection_ids": ["other"],
            "query": {
                "operation": "sum",
                "table": "discounts",
                "key": "campaign",
                "field": "amount",
                "unit": "percent",
                "unit_field": "unit",
                "where_field": "campaign",
            },
        },
        "product_lines": {
            "title": "Campaign product lines",
            "selection": "Campaign names",
            "query": {
                "operation": "join",
                "table": "campaign_products",
                "key": "record_id",
                "field": "product",
                "join_table": "product_lines",
                "join_key": "product",
                "join_field": "line",
                "where_field": "campaign",
            },
        },
    }
    manifest = _load_manifest(tmp_path, tables=tables, documents=documents, calculations=configurations)
    published = reviewed_calculations(manifest)
    assert published.keys() == configurations.keys()
    assert all(value.keys() == {"title", "selection", "revision", "operation"} for value in published.values())
    assert all(re.fullmatch(r"[0-9a-f]{64}", value["revision"]) for value in published.values())
    assert all(value["revision"] not in {manifest.manifest_sha256, revision} for value in published.values())
    assert reviewed_calculations(_load_manifest(tmp_path, tables=tables, documents=documents)) == {}

    evidence = reviewed_text_evidence(manifest, revision, source)
    snap = EvidenceSnapshot("s", (EvidenceDocument("f", revision, source, table_evidence=evidence),), True)
    for name, values, expected in (
        ("products", None, [("Boot",), ("Pole",)]),
        ("total_discounts", ["A", "B"], [("A", "17"), ("B", "29")]),
        ("product_lines", ["A"], [('["A","Boot"]', "Alpine")]),
    ):
        selection = ApprovedCalculationSelection(
            calculation_id=name, calculation_revision=published[name]["revision"], where_values=values
        )
        resolved = resolve_reviewed_calculation(manifest, selection)
        assert resolved is not None
        members, exact, total_unit = resolved
        assert total_unit is None
        assert members == (("other",) if name == "total_discounts" else ())
        result = execute_exhaustive_query(exact, snap, lambda _: True)
        assert result.status == "complete"
        assert [item.values for item in result.items] == expected
        assert [item.record_key_parts for item in result.items] == (
            [("A", "Boot")] if name == "product_lines" else [None] * len(expected)
        )
        if name == "product_lines":
            (item,) = result.items
            canonical_chars = sum(map(len, item.values)) + sum(
                len(c.quote) + len(c.file_id) + len(c.revision) + len(revision) for c in item.citations
            )
            monkeypatch.setattr("src.ingest.exhaustive.MAX_RESPONSE_CHARS", canonical_chars)
            limited = execute_exhaustive_query(exact, snap, lambda _: True)
            assert limited.status == "complete"
            assert [(entry.values, entry.record_key_parts) for entry in limited.items] == [(item.values, None)]
        assert result.total == ("46" if name == "total_discounts" else None)
        assert (
            resolve_reviewed_calculation(manifest, selection.model_copy(update={"calculation_revision": "f" * 64}))
            is None
        )
        assert (
            resolve_reviewed_calculation(
                manifest, selection.model_copy(update={"where_values": None if values else ["A"]})
            )
            is None
        )

    configured = configurations["total_discounts"]
    points = _load_manifest(
        tmp_path,
        tables=tables,
        documents=documents,
        calculations={"total_discounts": {**configured, "total_unit": "percentage points"}},
    )
    point_revision = reviewed_calculations(points)["total_discounts"]["revision"]
    stored = ApprovedCalculationSelection(
        calculation_id="total_discounts",
        calculation_revision=published["total_discounts"]["revision"],
        where_values=["A", "B"],
    )
    assert resolve_reviewed_calculation(points, stored) is None
    resolved = resolve_reviewed_calculation(points, stored.model_copy(update={"calculation_revision": point_revision}))
    assert resolved is not None
    members, exact, total_unit = resolved
    assert members == ("other",) and exact.unit == "percent" and total_unit == "percentage points"
    assert execute_exhaustive_query(exact, snap, lambda _: True).total == "46"


def test_reviewed_calculation_receipt_binds_definition_anchor_and_full_scope(tmp_path):
    tables = {"amounts": {"columns": ["key", "value", "value_unit"], "numeric": ["value"]}}
    documents = {"a" * 64: {"amounts": []}}
    calculation = {
        "title": "Total amount",
        "additional_collection_ids": ["additional"],
        "query": {"operation": "sum", "table": "amounts", "key": "key", "field": "value", "unit": "EUR"},
    }

    def resolve(selected, other_calculations=None, **options):
        manifest = _load_manifest(
            tmp_path,
            tables=tables,
            documents=options.pop("documents", documents),
            **options,
            calculations={"total": selected, **(other_calculations or {})},
        )
        return reviewed_calculations(manifest)["total"]["revision"]

    receipt = resolve(calculation)
    assert receipt == resolve({**calculation, "total_unit": None})
    assert receipt == resolve(calculation, documents={"b" * 64: {"amounts": []}})
    assert receipt == resolve(calculation, other_calculations={"other": {**calculation, "title": "Another total"}})
    assert receipt != resolve(calculation, collection_id="other_anchor")
    assert receipt != resolve(calculation, connection_id="other_connection")
    assert receipt != resolve({**calculation, "additional_collection_ids": ["other_additional"]})
    assert receipt != resolve({**calculation, "query": {**calculation["query"], "unit": "CZK"}})


@pytest.mark.parametrize(
    "updates,query_updates",
    [
        ({"selection": "Discount names"}, {}),
        ({"total_unit": "kilograms"}, {}),
        ({"total_unit": "percentage points"}, {"unit": "EUR"}),
        ({"additional_collection_ids": ["col"]}, {}),
        ({"additional_collection_ids": ["other", "other"]}, {}),
        ({"additional_collection_ids": [f"col_{n}" for n in range(8)]}, {}),
        ({}, {"where_values": ["A"]}),
        ({}, {"table": "unknown"}),
        ({}, {"unit_field": "absent"}),
        ({}, {"field": "code"}),
        ({}, {"key": "code"}),
        ({}, {"unit": None}),
    ],
)
def test_reviewed_manifest_rejects_invalid_calculation_definitions(tmp_path, updates, query_updates):
    tables = {
        "discounts": {
            "columns": ["code", "region", "rate", "rate_unit"],
            "numeric": ["rate"],
            "key": ["code", "region"],
        }
    }
    query = {"operation": "sum", "table": "discounts", "key": "record_id", "field": "rate", "unit": "percent"}
    with pytest.raises(InvalidReviewedEvidence):
        _load_manifest(
            tmp_path,
            tables=tables,
            documents={"a" * 64: {"discounts": []}},
            calculations={"total": {"title": "Total discounts", "query": {**query, **query_updates}, **updates}},
        )


@pytest.mark.parametrize("count,label", [(9, "Discount"), (8, "🌲" * 80)])
def test_reviewed_manifest_bounds_named_calculation_publication(tmp_path, count, label):
    calculation = {
        "title": label,
        "selection": label,
        "query": {"operation": "list", "table": "names", "key": "key", "field": "label", "where_field": "key"},
    }
    with pytest.raises(InvalidReviewedEvidence):
        _load_manifest(
            tmp_path,
            tables={"names": {"columns": ["key", "label"]}},
            documents={"a" * 64: {"names": []}},
            calculations={f"names_{i}": calculation for i in range(count)},
        )


@pytest.mark.parametrize("server_cursor", [None, "second"])
def test_mcp_calculation_discovery_resumes_complete_collections_after_budget_split(
    tmp_path, monkeypatch, server_cursor
):
    from cli.lib.document_query import compact_collection_listing
    from src.mcp_tooling import wire_size

    calculation = {
        "title": "L" * 80,
        "selection": "S" * 80,
        "query": {"operation": "list", "table": "records", "key": "key", "field": "name", "where_field": "name"},
    }
    definitions = {f"records_{i}_" + "a" * 54: calculation for i in range(8)}
    rows = []
    for collection_id in ("second", "first"):
        manifest = _load_manifest(
            tmp_path,
            collection_id=collection_id,
            tables={"records": {"columns": ["key", "name"]}},
            documents={"a" * 64: {"records": []}},
            calculations=definitions,
        )
        rows.append(
            {
                "id": collection_id,
                "name": collection_id.title(),
                "document_calculations": reviewed_calculations(manifest),
            }
        )
    payload = {"items": rows, "document_calculations_next_after": server_cursor}
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "0")
    complete = compact_collection_listing(payload, operation="list")
    prefix_budget = max(
        wire_size({**complete, "items": [row], "document_calculations_next_after": "second", "truncated": True})
        for row in complete["items"]
    )
    assert prefix_budget < wire_size(complete)
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", str(prefix_budget))
    first = compact_collection_listing(payload, operation="list")
    assert first["document_calculations_next_after"] == "first"
    (first_row,) = first["items"]
    assert first_row["id"] == "first" and first["truncated"] is True and wire_size(first) <= prefix_budget
    remaining = [row for row in rows if row["id"] > first["document_calculations_next_after"]]
    resumed = compact_collection_listing({**payload, "items": remaining}, operation="list")
    assert resumed["document_calculations_next_after"] == server_cursor
    (resumed_row,) = resumed["items"]
    assert resumed_row["id"] == "second" and wire_size(resumed) <= prefix_budget
    for row in (first_row, resumed_row):
        entries = row["document_calculations"]
        assert set(entries) == set(definitions)
        assert all(
            set(entry) == {"calculation_id", "title", "selection", "operation", "revision"}
            and entry["calculation_id"] == name
            for name, entry in entries.items()
        )
        assert all(entry["selection"].splitlines()[1:-1] == [calculation["selection"]] for entry in entries.values())
    assert compact_collection_listing(payload, operation="join") == {
        "items": [],
        "document_calculations_next_after": server_cursor,
    }
    budget = wire_size({**complete, "truncated": True})
    ordinary = {"id": "ordinary", "name": "Ordinary Collection", "description": "x" * budget}
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", str(budget))
    directory = compact_collection_listing({**payload, "items": [*rows, ordinary]})
    assert {row["id"] for row in directory["items"]} == {"first", "second"}
    assert directory["document_calculations_next_after"] == server_cursor
    assert directory["truncated"] is True and wire_size(directory) <= budget


def test_document_counts_keep_every_month_when_only_totals_fit(monkeypatch):
    from cli.lib.document_query import document_counts_for_tool
    from src.mcp_tooling import MCPOutputTooLarge, wire_size

    months = {f"{2024 + i // 12}-{i % 12 + 1:02}": 1 for i in range(32)}
    totals = {
        "status": "complete",
        "reason": None,
        "inventory_files": 47,
        "matched_files": 32,
        "distinct_contents": 32,
        "files_with_word": 32,
        "total_occurrences": 64,
        "by_month": months,
    }
    files = [
        {
            "file_id": f"cf_{i:016x}",
            "filename": f"Report {month}-01.md",
            "filename_date": f"{month}-01",
            "source_url": f"https://example.org/reports/{i}",
            "sha256": f"{i:064x}",
            "occurrences": 2,
        }
        for i, month in enumerate(months)
    ]
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "1500")
    result = document_counts_for_tool({**totals, "files": files})
    assert {key: result[key] for key in totals} == totals
    assert result["truncated"] and not result["files"] and wire_size(result) <= 1500
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", str(wire_size(result) - 1))
    with pytest.raises(MCPOutputTooLarge):
        document_counts_for_tool({**totals, "files": files})


def test_reviewed_calculation_checks_only_the_participating_member_contract(tmp_path):
    source = '1.0 North Prague 17 CZK\nC1 ["red","blue"]\nblue red Label'
    revision = hashlib.sha256(source.encode()).hexdigest()
    invoices = {
        "columns": ["invoice", "branch", "region", "amount", "unit"],
        "numeric": ["invoice", "amount"],
        "key": ["invoice", "branch"],
    }
    targets = {"columns": ["product", "market", "label"], "key": ["product", "market"]}
    tables = {"invoices": invoices, "holders": {"columns": ["client", "target"]}, "targets": targets}
    rows = [[(n, *word.span()) for word in re.finditer(r"\S+", line)] for n, line in enumerate(source.splitlines(), 1)]
    coverage = {name: [row] for name, row in zip(tables, rows, strict=True)}
    anchor = _load_manifest(tmp_path, tables=tables, documents={revision: coverage})
    total = ExhaustiveQuery("sum", "invoices", "record_id", "amount", unit="CZK", unit_field="unit")
    join = ExhaustiveQuery(
        "join", "holders", "client", "target", join_table="targets", join_key="record_id", join_field="label"
    )

    def member_contract(update, member_coverage=coverage):
        manifest = _load_manifest(
            tmp_path, collection_id="member", tables={**tables, **update}, documents={revision: member_coverage}
        )
        evidence = reviewed_text_evidence(manifest, revision, source)
        assert evidence is not None
        return evidence

    assert reviewed_calculation_evidence_matches(anchor, total, member_contract({}))
    assert reviewed_calculation_evidence_matches(
        anchor, total, member_contract({"targets": {**targets, "key": ["market", "product"]}})
    )
    assert reviewed_calculation_evidence_matches(anchor, total, member_contract({}, {"holders": coverage["holders"]}))
    assert not reviewed_calculation_evidence_matches(
        anchor, total, member_contract({"invoices": {**invoices, "key": ["invoice", "region"]}})
    )
    assert not reviewed_calculation_evidence_matches(
        anchor, total, member_contract({"invoices": {**invoices, "numeric": ["amount"]}})
    )
    assert not reviewed_calculation_evidence_matches(
        anchor, join, member_contract({"targets": {**targets, "key": ["market", "product"]}})
    )
