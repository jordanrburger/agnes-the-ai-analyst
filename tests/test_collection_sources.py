"""``src/collection_sources.py`` — the connected system a Collection mirrors.

TEAG-21: a chat agent asked for a document "in SharePoint" found no mount,
no connector CLI and no Microsoft 365 MCP server, and told the user it had
no SharePoint access — while the mirror sat in a collection called
``00_Customers`` whose metadata never said where it came from. The
descriptor under test is what every read surface now shows for such a
collection, derived from the connection's own scope pointer.
"""

from __future__ import annotations

from src.collection_sources import (
    collection_source,
    collection_sources,
    collection_sources_from_connections,
    source_type_label,
)


def _sharepoint(*scopes: dict, connection_id="conn-1", name="Corp SharePoint") -> dict:
    return {
        "id": connection_id,
        "name": name,
        "source_type": "sharepoint",
        "config": {"tenant_id": "t", "client_id": "c", "scopes": list(scopes)},
    }


class TestDescriptor:
    def test_scope_pointer_becomes_a_descriptor(self):
        out = collection_sources_from_connections(
            [
                _sharepoint(
                    {"source_scope_id": "s1", "display_path": "Shared Documents/00_Customers", "collection_id": "col_a"}
                )
            ]
        )
        assert set(out) == {"col_a"}
        src = out["col_a"]
        assert src["type"] == "sharepoint"
        assert src["type_label"] == "SharePoint"
        assert src["connection_id"] == "conn-1"
        assert src["connection_name"] == "Corp SharePoint"
        assert src["paths"] == ["Shared Documents/00_Customers"]
        # The one-liner every card, table cell and prompt bullet renders —
        # it must name the SYSTEM first, since that is the word a user says.
        assert src["label"] == "SharePoint · Corp SharePoint · Shared Documents/00_Customers"

    def test_many_scopes_into_one_collection_merge_paths(self):
        """Bulk-add routes several folders into ONE shared collection; the
        descriptor lists them all, sorted and de-duplicated, and the label
        stays a one-liner by naming two and counting the rest."""
        out = collection_sources_from_connections(
            [
                _sharepoint(
                    {"source_scope_id": "s1", "display_path": "/Clients/Acme/", "collection_id": "col_a"},
                    {"source_scope_id": "s2", "display_path": "Clients/Beta", "collection_id": "col_a"},
                    {"source_scope_id": "s3", "display_path": "Clients/Acme", "collection_id": "col_a"},
                    {"source_scope_id": "s4", "display_path": "Clients/Gamma", "collection_id": "col_a"},
                )
            ]
        )
        src = out["col_a"]
        assert src["paths"] == ["Clients/Acme", "Clients/Beta", "Clients/Gamma"]
        assert src["label"] == "SharePoint · Corp SharePoint · Clients/Acme, Clients/Beta (+1 more)"

    def test_unreferenced_collection_has_no_source(self):
        out = collection_sources_from_connections([_sharepoint({"source_scope_id": "s1", "collection_id": "col_a"})])
        assert "col_other" not in out
        # A scope with no display path still yields a descriptor — the
        # system and connection are the part that matters to the agent.
        assert out["col_a"]["paths"] == []
        assert out["col_a"]["label"] == "SharePoint · Corp SharePoint"

    def test_two_connections_claiming_one_collection_keep_the_first(self, caplog):
        first = _sharepoint(
            {"source_scope_id": "s1", "display_path": "A", "collection_id": "col_a"}, connection_id="c1"
        )
        second = _sharepoint(
            {"source_scope_id": "s9", "display_path": "B", "collection_id": "col_a"}, connection_id="c2", name="Other"
        )
        with caplog.at_level("WARNING"):
            out = collection_sources_from_connections([first, second])
        assert out["col_a"]["connection_id"] == "c1"
        assert out["col_a"]["paths"] == ["A"]
        assert "two source connections" in caplog.text

    def test_tolerates_malformed_rows(self):
        """Read-path helper: a stray non-dict scope, a config that is not a
        dict, a scope with no collection_id — none may raise."""
        rows = [
            {"id": "x", "name": "X", "source_type": "sharepoint", "config": "not-a-dict"},
            {
                "id": "y",
                "name": "Y",
                "source_type": "sharepoint",
                "config": {"scopes": ["junk", None, {"display_path": "p"}]},
            },
            None,
            _sharepoint({"source_scope_id": "s1", "display_path": "Docs", "collection_id": "col_a"}),
        ]
        out = collection_sources_from_connections(rows)  # type: ignore[arg-type]
        assert set(out) == {"col_a"}


class TestTypeLabel:
    def test_known_types_use_the_brand_spelling(self):
        assert source_type_label("sharepoint") == "SharePoint"
        assert source_type_label("google_drive") == "Google Drive"

    def test_unknown_type_is_still_readable(self):
        assert source_type_label("box_enterprise") == "Box Enterprise"
        assert source_type_label("") == "Connected source"
        assert source_type_label(None) == "Connected source"

    def test_unknown_type_label_flows_into_the_descriptor(self):
        out = collection_sources_from_connections(
            [
                {
                    "id": "c",
                    "name": "Files",
                    "source_type": "box_enterprise",
                    "config": {"scopes": [{"collection_id": "col_a", "display_path": "Root"}]},
                }
            ]
        )
        assert out["col_a"]["label"] == "Box Enterprise · Files · Root"


class TestRepositoryRead:
    def test_reads_the_connections_repo_once(self, monkeypatch):
        calls = []

        class _Repo:
            def list(self):
                calls.append(1)
                return [_sharepoint({"source_scope_id": "s1", "display_path": "Docs", "collection_id": "col_a"})]

        monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _Repo())
        out = collection_sources()
        assert out["col_a"]["type"] == "sharepoint"
        assert collection_source("col_a")["label"].startswith("SharePoint")
        assert collection_source("col_nope") is None
        assert collection_source("") is None
        assert len(calls) == 3  # one read per public call, never per collection

    def test_fails_empty_when_the_repo_is_unavailable(self, monkeypatch):
        class _Repo:
            def list(self):
                raise RuntimeError("no such table: source_connections")

        monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _Repo())
        assert collection_sources() == {}
        assert collection_source("col_a") is None
