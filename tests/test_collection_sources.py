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
    connections_for_collection,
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

    def test_split_siblings_feeding_one_collection_aggregate_into_one_family(self, caplog):
        """A site split (`apply_split`) routes every sibling's folders into
        ONE shared collection. The descriptor must list every folder and name
        the family once — and must NOT log it as a clash, since this is
        exactly what the split wrote on purpose (Devin Review on #2577)."""
        part1 = {
            "id": "c-part-1",
            "name": "Corp — part 1/2",
            "source_type": "sharepoint",
            "config": {
                "split": {"parent_connection_id": "c-parent", "part": 1, "n": 2},
                "scopes": [{"source_scope_id": "f1", "display_path": "Clients/Acme", "collection_id": "col_shared"}],
            },
        }
        part2 = {
            "id": "c-part-2",
            "name": "Corp — part 2/2",
            "source_type": "sharepoint",
            "config": {
                "split": {"parent_connection_id": "c-parent", "part": 2, "n": 2},
                "scopes": [{"source_scope_id": "f2", "display_path": "Clients/Beta", "collection_id": "col_shared"}],
            },
        }
        with caplog.at_level("WARNING"):
            out = collection_sources_from_connections([part1, part2])
        src = out["col_shared"]
        assert src["paths"] == ["Clients/Acme", "Clients/Beta"]
        assert src["connections"] == [
            {"id": "c-part-1", "name": "Corp — part 1/2"},
            {"id": "c-part-2", "name": "Corp — part 2/2"},
        ]
        # The first feeder is the one the write guard names, kept stable.
        assert src["connection_id"] == "c-part-1"
        assert src["connection_name"] == "Corp — part 1/2"
        assert src["label"] == "SharePoint · Corp (2 parts) · Clients/Acme, Clients/Beta"
        assert "not one split family" not in caplog.text

    def test_unrelated_connections_sharing_a_collection_aggregate_but_warn(self, caplog):
        """Nothing writes this shape on purpose, so it is flagged — but the
        label still says where the files really come from, both of them."""
        first = _sharepoint(
            {"source_scope_id": "s1", "display_path": "A", "collection_id": "col_a"}, connection_id="c1"
        )
        second = _sharepoint(
            {"source_scope_id": "s9", "display_path": "B", "collection_id": "col_a"}, connection_id="c2", name="Other"
        )
        with caplog.at_level("WARNING"):
            out = collection_sources_from_connections([first, second])
        assert out["col_a"]["connection_id"] == "c1"
        assert out["col_a"]["paths"] == ["A", "B"]
        assert out["col_a"]["label"] == "SharePoint · Corp SharePoint, Other · A, B"
        assert "not one split family" in caplog.text

    def test_single_connection_descriptor_still_carries_the_connections_list(self):
        out = collection_sources_from_connections(
            [_sharepoint({"source_scope_id": "s1", "display_path": "Docs", "collection_id": "col_a"})]
        )
        assert out["col_a"]["connections"] == [{"id": "conn-1", "name": "Corp SharePoint"}]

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


class TestConnectionsForCollection:
    """The write guard's half of the one interpreter —
    `app/api/collections.py::source_managing_connection` reports the FIRST
    of these, so the guard and the label can never disagree on which
    connection feeds a collection or on what a malformed scope means."""

    def test_lists_every_feeder_once_in_order(self):
        a = _sharepoint(
            {"source_scope_id": "s1", "display_path": "X", "collection_id": "col_a"},
            {"source_scope_id": "s2", "display_path": "Y", "collection_id": "col_a"},
            connection_id="c1",
        )
        b = _sharepoint({"source_scope_id": "s3", "display_path": "Z", "collection_id": "col_a"}, connection_id="c2")
        assert [c["id"] for c in connections_for_collection("col_a", [a, b])] == ["c1", "c2"]
        assert connections_for_collection("col_other", [a, b]) == []
        assert connections_for_collection("", [a, b]) == []

    def test_shares_the_malformed_row_tolerance(self):
        rows = [
            {"id": "x", "name": "X", "source_type": "sharepoint", "config": "not-a-dict"},
            {"id": "y", "name": "Y", "source_type": "sharepoint", "config": {"scopes": ["junk", None, {}]}},
            None,
            _sharepoint({"source_scope_id": "s1", "display_path": "Docs", "collection_id": "col_a"}),
        ]
        assert [c["id"] for c in connections_for_collection("col_a", rows)] == ["conn-1"]  # type: ignore[arg-type]

    def test_reads_the_repo_when_no_rows_are_given(self, monkeypatch):
        class _Repo:
            def list(self):
                return [_sharepoint({"source_scope_id": "s1", "collection_id": "col_a"})]

        monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _Repo())
        assert [c["id"] for c in connections_for_collection("col_a")] == ["conn-1"]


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

    def test_display_read_fails_empty_when_the_repo_is_unavailable(self, monkeypatch):
        """A label goes missing; a list, a page or the prompt never breaks."""

        class _Repo:
            def list(self):
                raise RuntimeError("no such table: source_connections")

        monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _Repo())
        assert collection_sources() == {}
        assert collection_source("col_a") is None

    def test_write_guard_read_fails_closed_when_the_repo_is_unavailable(self, monkeypatch):
        """CWE-703 (Devin Review on #2577): `connections_for_collection` is
        what the 409 write guard reads. If it answered `[]` on a repository
        failure, every managed collection would look ordinary for as long as
        the table is unreadable and a hand upload would sail into a mirrored
        corpus. The failure must propagate so the caller refuses."""
        import pytest

        class _Repo:
            def list(self):
                raise RuntimeError("no such table: source_connections")

        monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _Repo())
        with pytest.raises(RuntimeError):
            connections_for_collection("col_a")
        # Rows handed in directly never touch the repository at all.
        assert connections_for_collection("col_a", []) == []
