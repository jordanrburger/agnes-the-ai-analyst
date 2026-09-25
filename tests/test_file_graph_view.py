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
    assert row["attrs"] == [{"label": "Role", "value": "CTO", "differs_elsewhere": True, "elsewhere": []}]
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
