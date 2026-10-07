"""Pure view-model helpers behind the file page's graph card (TEAG-237)."""

from __future__ import annotations

import pytest

from app.web.file_graph_view import build_view, format_value, humanize_key, humanize_slug, plural_label


@pytest.mark.parametrize(
    ("type_name", "n", "expected"),
    [
        ("client", 1, "client"),
        ("client", 3, "clients"),
        ("person", 2, "people"),
        ("company", 2, "companies"),
        ("service_offering", 2, "service offerings"),
        ("business_process", 2, "business processes"),
        ("survey", 2, "surveys"),
    ],
)
def test_plural_label(type_name, n, expected):
    assert plural_label(type_name, n) == expected


def test_humanize_slug_titles_a_typed_slug_and_leaves_an_opaque_id_alone():
    assert humanize_slug("client:northwind-trading", "client") == "Northwind Trading"
    assert humanize_slug("f_8c1e2a", "client") == "f_8c1e2a"


def test_humanize_key_and_values():
    assert humanize_key("deal_size") == "Deal size"
    assert format_value(["a", "b"]) == "a, b"
    assert format_value(True) == "yes"


def test_build_view_prefers_the_files_own_name_and_keeps_it_out_of_the_attributes():
    summary = {
        "total_nodes": 1,
        "total_edges": 1,
        "type_counts": {"person": 1},
        "nodes": [
            {
                "id": "n1",
                "type": "person",
                "display_name": "person:ada-novak",
                "attrs": [
                    {"key": "name", "value": "Ada Novák", "differs_elsewhere": False},
                    {"key": "role", "value": "CTO", "differs_elsewhere": True},
                ],
                "quotes": [{"quote": "Ada Novák, CTO.", "document_date": None}],
            }
        ],
        "edges": [
            {
                "id": "e1",
                "type": "works_at",
                "src": {"id": "n1", "type": "person", "display_name": "person:ada-novak"},
                "dst": {"id": "n2", "type": "client", "display_name": "client:northwind"},
                "quotes": [],
            }
        ],
    }
    view = build_view(summary, status={"state": "extracted"})
    (group,) = view["groups"]
    assert group["label"] == "Person"
    (row,) = group["rows"]
    assert row["title"] == "Ada Novák"
    assert row["attrs"] == [
        {"label": "Role", "is_name": False, "value": "CTO", "differs_elsewhere": True, "elsewhere": []}
    ]
    (edge,) = view["edges"]
    assert (edge["src"], edge["label"], edge["dst"]) == ("Ada Novák", "works at", "Northwind")
    assert view["type_counts"] == [{"type": "person", "label": "person", "n": 1}]


def test_an_opaque_id_becomes_unnamed_and_a_disagreement_links_to_its_document():
    summary = {
        "nodes": [
            {
                "id": "f_8c1e2a",
                "type": "engagement",
                "display_name": "f_8c1e2a",
                "attrs": [
                    {
                        "key": "status",
                        "value": "active",
                        "differs_elsewhere": True,
                        "elsewhere": [
                            {
                                "value": "on hold",
                                "documents": [
                                    {
                                        "name": "May update.md",
                                        "date": "2026-05-12",
                                        "file_id": "cf 2",
                                        "collection_slug": "eng",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "quotes": [],
            }
        ],
        "edges": [],
    }
    view = build_view(summary, status={"state": "extracted"})
    (row,) = view["groups"][0]["rows"]
    assert row["title"] == "Unnamed engagement"
    (other,) = row["attrs"][0]["elsewhere"]
    assert other["value"] == "on hold"
    assert other["documents"][0]["url"] == "/library/eng/f/cf%202"


def test_a_long_group_folds_behind_show_more():
    nodes = [
        {"id": f"n{i}", "type": "person", "display_name": f"person:p-{i}", "attrs": [], "quotes": []} for i in range(8)
    ]
    (group,) = build_view({"nodes": nodes, "edges": []}, status={"state": "extracted"})["groups"]
    assert len(group["rows"]) == 5 and len(group["more"]) == 3
    assert group["more_label"] == "people"
    assert group["label"] == "People"


def test_humanize_slug_strips_a_type_prefix_it_was_not_told_about():
    assert humanize_slug("client:contoso-holdings", None) == "Contoso Holdings"


def _status_with(monkeypatch, entry):
    import src.collection_sources as collection_sources
    from connectors.sharepoint import state_store

    from app.web.file_graph_view import extraction_status

    monkeypatch.setattr(
        collection_sources, "connections_for_collection", lambda _cid: [{"id": "c1", "source_type": "sharepoint"}]
    )
    monkeypatch.setattr(state_store, "get_doc_entry", lambda _k, _c, _f: entry)
    return extraction_status(collection_id="col", file_id="f1", has_facts=False, is_admin=False)


def test_a_duplicate_copy_says_its_facts_live_on_the_original(monkeypatch):
    status = _status_with(monkeypatch, {"status": "done", "claims_on_file_id": "f0", "at": "2026-09-03T10:00:00Z"})
    assert status["state"] == "duplicate"
    assert "exact copy" in status["message"]


def test_a_done_entry_pointing_at_itself_is_still_empty(monkeypatch):
    assert _status_with(monkeypatch, {"status": "done", "claims_on_file_id": "f1"})["state"] == "empty"


@pytest.mark.parametrize("ledger_status", ["ingest_refused", "no_claims"])
def test_a_retry_status_reads_as_pending(monkeypatch, ledger_status):
    status = _status_with(monkeypatch, {"status": ledger_status, "retry_count": 1})
    assert status["state"] == "pending"
    assert "retried" in status["message"]


def test_the_failure_reason_is_for_admins_only(monkeypatch):
    entry = {"status": "failed", "reason": "model reply could not be parsed"}
    assert _status_with(monkeypatch, entry)["detail"] is None  # a non-admin reader

    import src.collection_sources as collection_sources
    from connectors.sharepoint import state_store

    from app.web.file_graph_view import extraction_status

    monkeypatch.setattr(
        collection_sources, "connections_for_collection", lambda _cid: [{"id": "c1", "source_type": "sharepoint"}]
    )
    monkeypatch.setattr(state_store, "get_doc_entry", lambda _k, _c, _f: entry)
    admin = extraction_status(collection_id="col", file_id="f1", has_facts=False, is_admin=True)
    assert admin["detail"] == "model reply could not be parsed"


def test_rows_that_tie_on_the_name_keep_a_stable_order():
    nodes = [{"id": f"n{i}", "type": "person", "display_name": f"n{i}", "attrs": [], "quotes": []} for i in (3, 1, 2)]
    (group,) = build_view({"nodes": nodes, "edges": []}, status={"state": "extracted"})["groups"]
    assert [r["id"] for r in group["rows"]] == ["n1", "n2", "n3"]
    assert {r["title"] for r in group["rows"]} == {"Unnamed person"}


def test_a_disagreement_about_the_name_is_still_shown():
    summary = {
        "nodes": [
            {
                "id": "n1",
                "type": "client",
                "display_name": "client:northwind",
                "attrs": [
                    {
                        "key": "name",
                        "value": "Northwind Trading",
                        "differs_elsewhere": True,
                        "elsewhere": [{"value": "Northwind Group", "documents": [{"name": "B.md"}]}],
                    }
                ],
                "quotes": [],
            }
        ],
        "edges": [],
    }
    (row,) = build_view(summary, status={"state": "extracted"})["groups"][0]["rows"]
    assert row["title"] == "Northwind Trading"
    assert row["attrs"] == []  # the name is the title, not a row attribute
    (d,) = row["disagreements"]
    assert d["label"] == "Name" and d["elsewhere"][0]["value"] == "Northwind Group"


def test_an_empty_done_entry_is_neutral_for_a_reader_and_precise_for_an_admin(monkeypatch):
    """A reader's empty summary may be empty because audience rules hid
    what was extracted; the graph never says so (spec S1)."""
    import src.collection_sources as collection_sources
    from connectors.sharepoint import state_store

    from app.web.file_graph_view import extraction_status

    monkeypatch.setattr(
        collection_sources, "connections_for_collection", lambda _cid: [{"id": "c1", "source_type": "sharepoint"}]
    )
    monkeypatch.setattr(state_store, "get_doc_entry", lambda _k, _c, _f: {"status": "done", "nodes": 3})
    reader = extraction_status(collection_id="col", file_id="f1", has_facts=False, is_admin=False)
    admin = extraction_status(collection_id="col", file_id="f1", has_facts=False, is_admin=True)
    assert "for you to see" in reader["message"] and "matched" not in reader["message"]
    assert "matched" in admin["message"]
